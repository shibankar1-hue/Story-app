"""Turn a text-based PDF into a reflowable EPUB.

Once a PDF is an EPUB, the Kindle can change font, size, margins and line
spacing like any store-bought book. Works for PDFs that contain real text
(novels, reports, most e-books). Scanned PDFs have only pictures of text:
use `kindlefix pdf` for those instead.

The conversion:
* drops running headers, footers and page numbers (lines repeated on many pages)
* moves footnotes out of the text to a Notes section at the end of each chapter
* joins lines into paragraphs, and paragraphs split across pages
* repairs words hyphenated at line ends
* turns larger/bold lines into headings and builds chapters from the PDF outline
* keeps pictures, converted to greyscale for e-ink
"""

from __future__ import annotations

import html
import io
import os
import re
import uuid
import zipfile
from collections import Counter
from dataclasses import dataclass, field

import pymupdf
from PIL import Image

from . import imaging

_DIGITS = re.compile(r"\d+")
_PAGE_NO = re.compile(r"^[\divxlcdm.\s]{1,10}$", re.I)
# A paragraph ending with one of these is finished; anything else may continue
# on the next page (a colon or semicolon does not end a paragraph).
_SENTENCE_END = tuple('.!?"”’')


@dataclass
class Para:
    text: str
    kind: str = "p"  # p | h2 | h3 | img | note
    data: bytes | None = None
    top: bool = False  # first text on its page (chapter openings)


@dataclass
class Chapter:
    title: str
    paras: list[Para] = field(default_factory=list)

    def text_len(self) -> int:
        return sum(len(p.text) for p in self.paras if p.kind == "p")


@dataclass
class ReflowReport:
    pages: int = 0
    chapters: int = 0
    paragraphs: int = 0
    images: int = 0
    notes: int = 0
    dropped_lines: int = 0
    text_chars: int = 0


def _line_text(line: dict) -> str:
    return "".join(s["text"] for s in line["spans"]).strip()


def _line_size(line: dict) -> float:
    sizes = [(len(s["text"].strip()), s["size"]) for s in line["spans"] if s["text"].strip()]
    if not sizes:
        return 0
    return max(sizes)[1]


def _line_bold(line: dict) -> bool:
    spans = [s for s in line["spans"] if s["text"].strip()]
    return bool(spans) and all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans)


def _norm(text: str) -> str:
    """Letters only, so OCR variants of a running header ("4 O BJECT", "OBJ ECT 5") match."""
    return re.sub(r"[^a-z]", "", text.lower())


def _join(a: str, b: str) -> str:
    if not a:
        return b
    if a.endswith("-") and b[:1].islower() and len(a) > 1 and a[-2].isalpha():
        return a[:-1] + b
    if a.endswith("­"):
        return a[:-1] + b
    return a + " " + b


def _body_size(blocks: list[dict]) -> float | None:
    """Most common font size by amount of text."""
    sizes: Counter[float] = Counter()
    for b in blocks:
        if b["type"] == 0:
            for line in b["lines"]:
                for s in line["spans"]:
                    sizes[round(s["size"] * 2) / 2] += len(s["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else None


def _repeated_lines(pages: list[list[dict]], heights: list[float]) -> set[str]:
    """Header/footer lines: text in the top or bottom 8% that repeats on several pages."""
    counts: Counter[str] = Counter()
    for blocks, h in zip(pages, heights):
        seen = set()
        for b in blocks:
            if b["type"] != 0:
                continue
            for line in b["lines"]:
                y0, y1 = line["bbox"][1], line["bbox"][3]
                if y1 < h * 0.08 or y0 > h * 0.92:
                    seen.add(_norm(_line_text(line)))
        counts.update(seen)
    limit = max(3, len(pages) * 0.02)
    return {t for t, c in counts.items() if c >= limit and t}


def _image_bytes(block: dict, max_size: tuple[int, int]) -> bytes | None:
    try:
        img = Image.open(io.BytesIO(block["image"]))
        img.load()
    except Exception:
        return None
    if img.width < 64 or img.height < 64:
        return None
    img = imaging.fit_within(imaging.enhance(img, gamma=1.2, sharpen=False, quantize=False), *max_size)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


@dataclass
class _Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    bold: bool = False
    italic: bool = False
    image: bytes | None = None


_MARKER = re.compile(r"^(\d{1,3}|[z*†‡])(\s|$)")


def _page_lines(blocks: list[dict]) -> list[_Line]:
    """Visual lines of a page, top to bottom; pieces on the same baseline are joined."""
    raw: list[_Line] = []
    for b in blocks:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            spans = [sp for sp in line["spans"] if sp["text"].strip()]
            if not spans:
                continue
            x0, y0, x1, y1 = line["bbox"]
            raw.append(_Line(
                _line_text(line), x0, y0, x1, y1, _line_size(line),
                bold=all(sp["flags"] & 16 or "bold" in sp["font"].lower() for sp in spans),
                italic=all(sp["flags"] & 2 or "italic" in sp["font"].lower() for sp in spans),
            ))
    raw.sort(key=lambda l: (round(l.y0 / 3), l.x0))
    lines: list[_Line] = []
    for l in raw:
        prev = lines[-1] if lines else None
        if prev and abs(l.y0 - prev.y0) < 3 and l.x0 >= prev.x0:
            lines[-1] = _Line(
                prev.text + " " + l.text, prev.x0, min(prev.y0, l.y0), max(prev.x1, l.x1), max(prev.y1, l.y1),
                max((prev, l), key=lambda z: len(z.text)).size, prev.bold and l.bold, prev.italic and l.italic,
            )
        else:
            lines.append(l)
    return lines


def _pct(values: list[float], q: float) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(len(v) * q))]


def extract(doc: pymupdf.Document, max_img: tuple[int, int], report: ReflowReport) -> list[tuple[int, Para]]:
    """All paragraphs, headings, pictures and footnotes with the (1-based) page they start on.

    Works from page geometry (line spacing, indents, position) rather than
    font size alone, because scanned-and-OCRed books report noisy sizes.
    """
    pages = [page.get_text("dict", sort=True)["blocks"] for page in doc]
    heights = [page.rect.height for page in doc]
    repeated = _repeated_lines(pages, heights)
    doc_body = _body_size([b for blocks in pages for b in blocks]) or 11.0

    out: list[tuple[int, Para]] = []
    for pno, (blocks, h) in enumerate(zip(pages, heights), start=1):
        report.pages += 1
        body = _body_size(blocks) or doc_body

        lines = []
        for l in _page_lines(blocks):
            edge = l.y1 < h * 0.08 or l.y0 > h * 0.92
            small = l.size < body * 1.15
            if edge and (
                _PAGE_NO.match(l.text)
                or (_norm(l.text) in repeated and small)
                or (l.y1 < h * 0.08 and l.size < body * 0.85 and len(l.text) < 80)
            ):
                report.dropped_lines += 1  # running header, footer or page number
                continue
            if l.size < body * 0.65 and len(l.text) <= 4:
                report.dropped_lines += 1  # stray footnote marker
                continue
            lines.append(l)
        for b in blocks:
            if b["type"] == 1:
                data = _image_bytes(b, max_img)
                if data:
                    x0, y0, x1, y1 = b["bbox"]
                    lines.append(_Line("", x0, y0, x1, y1, body, image=data))
                    report.images += 1
        lines.sort(key=lambda l: l.y0)
        text_lines = [l for l in lines if l.image is None]
        if not text_lines:
            out += [(pno, Para("", "img", l.image)) for l in lines]
            continue

        gaps = [b.y0 - a.y0 for a, b in zip(text_lines, text_lines[1:]) if b.y0 - a.y0 > body * 0.5]
        spacing = _pct(gaps, 0.5) if gaps else body * 1.4
        left = _pct([l.x0 for l in text_lines], 0.1)
        right = _pct([l.x1 for l in text_lines], 0.9)
        width = max(1.0, right - left)

        # Footnotes: after a wider gap in the lower part of the page, starting
        # with a note number or set in smaller type.
        note_start = len(lines)
        for i in range(1, len(lines)):
            l, prev = lines[i], lines[i - 1]
            if l.image is None and l.y0 > h * 0.55 and l.y0 - prev.y0 >= spacing * 1.4 and (
                _MARKER.match(l.text) or l.size <= body * 0.85
            ):
                note_start = i
                break
        for l in lines[note_start:]:
            if l.image is not None:
                out.append((pno, Para("", "img", l.image)))
            elif _MARKER.match(l.text) or not out or out[-1][1].kind != "note" or out[-1][0] != pno:
                out.append((pno, Para(l.text, "note")))
                report.notes += 1
            else:
                out[-1] = (pno, Para(_join(out[-1][1].text, l.text), "note"))

        # Body: group lines into paragraphs.
        paras: list[list[_Line]] = []
        prev = None
        for l in lines[:note_start]:
            if l.image is not None:
                paras.append([l])
                prev = None
                continue
            new = (
                prev is None
                or paras[-1][0].image is not None
                or l.y0 - prev.y0 > spacing * 1.6
                or (body * 0.6 < l.x0 - left < width * 0.25 and abs(l.x0 - prev.x0) > body * 0.6)
                or (prev.text.rstrip().endswith(_SENTENCE_END) and prev.x1 < right - width * 0.12)
            )
            if new:
                paras.append([l])
            else:
                paras[-1].append(l)
            prev = l

        for idx, group in enumerate(paras):
            if group[0].image is not None:
                out.append((pno, Para("", "img", group[0].image)))
                continue
            text = ""
            for l in group:
                text = _join(text, l.text)
            first = group[0]
            gap_before = first.y0 - paras[idx - 1][-1].y0 if idx else 999
            nxt = paras[idx + 1][0] if idx + 1 < len(paras) else None
            gap_after = nxt.y0 - group[-1].y0 if nxt is not None else 999
            size = max(l.size for l in group)
            isolated = gap_before >= spacing * 1.5 and gap_after >= spacing * 1.25
            styled = (
                size >= body * 1.2
                or all(l.bold or l.italic for l in group)
                or (sum(c.isupper() for c in text) > 0.7 * sum(c.isalpha() for c in text) and len(text) < 60)
                or (first.x0 - left > width * 0.15 and right - group[-1].x1 > width * 0.15)  # centred
            )
            kind = "p"
            if isolated and styled and len(group) <= 2 and len(text) < 90 and not text.endswith((",", ";")):
                kind = "h2" if size >= body * 1.25 else "h3"
            out.append((pno, Para(text, kind, top=idx == 0)))

    # Re-join paragraphs split by a page break (footnotes in between are skipped over).
    merged: list[tuple[int, Para]] = []
    last_body = None  # index in merged of the last body paragraph
    for pno, p in out:
        if p.kind == "note":
            merged.append((pno, p))
            continue
        if (
            p.kind == "p"
            and p.top
            and last_body is not None
            and merged[last_body][1].kind == "p"
            and not merged[last_body][1].text.rstrip().endswith(_SENTENCE_END)
            and (
                p.text[:1].islower()
                or p.text[:1] in "(,;:\u2014-'\u2018"
                # the previous page stopped mid-sentence ("by reference to" / "Marx. ...")
                or merged[last_body][1].text.rstrip()[-1:].isalnum()
                or merged[last_body][1].text.rstrip().endswith((",", ";", ":", "\u2014"))
            )
        ) or (
            p.kind == "p" and p.top and last_body is not None and merged[last_body][1].kind == "p"
            and merged[last_body][1].text.rstrip().endswith("-")
        ):
            prev_pno, prev = merged[last_body]
            merged[last_body] = (prev_pno, Para(_join(prev.text, p.text), top=prev.top))
            continue
        merged.append((pno, p))
        if p.kind != "img":
            last_body = len(merged) - 1
    return merged


def _clean_title(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" .")
    # OCR often spaces out letters in titles: "D i d" -> "Did", "I N" -> "IN", "I I I" -> "III".
    text = re.sub(r"\b(?:[A-Za-z] )+[A-Za-z]\b", lambda m: m.group(0).replace(" ", ""), text)
    return re.sub(r"\s+([?!:;,])", r"\1", text)


def _chapters(doc: pymupdf.Document, paras: list[tuple[int, Para]], title: str) -> list[Chapter]:
    toc = [(lvl, t.strip(), pg) for lvl, t, pg in doc.get_toc() if pg > 0 and t.strip()]
    top = min((lvl for lvl, _, _ in toc), default=1)
    starts = [(pg, t) for lvl, t, pg in toc if lvl == top]
    chapters: list[Chapter] = [Chapter(title)]
    if len(starts) >= 2:
        starts.sort()
        idx = 0
        for pno, p in paras:
            while idx < len(starts) and pno >= starts[idx][0]:
                chapters.append(Chapter(starts[idx][1]))
                idx += 1
            chapters[-1].paras.append(p)
    else:
        # No outline: a heading that opens a page starts a chapter.
        opening = False
        for pno, p in paras:
            if p.kind in ("h2", "h3") and (p.top or (opening and p.kind == "h2")) and len(p.text) < 120:
                if opening:  # consecutive heading lines form one title
                    chapters[-1].title = _clean_title(chapters[-1].title) + " \u00b7 " + _clean_title(p.text)
                else:
                    chapters.append(Chapter(_clean_title(p.text)))
                    opening = True
                continue
            opening = opening and p.kind == "img"
            chapters[-1].paras.append(p)
        if len(chapters) < 3:  # no usable headings: plain sections
            flat = [p for c in chapters for p in c.paras]
            chapters = [Chapter(title)]
            for i in range(0, len(flat), 120):
                chapters.append(Chapter(f"Section {i // 120 + 1}", flat[i : i + 120]))

    # A part-title page ("II") with no text of its own merges into the chapter after it.
    result: list[Chapter] = []
    pending = ""
    for c in chapters:
        title = f"{pending} · {c.title}" if pending else c.title
        if c.text_len() < 200 and not any(p.kind == "img" for p in c.paras) and c is not chapters[-1]:
            pending = title if not c.paras or all(p.kind == "note" for p in c.paras) else ""
            if not pending:
                result.append(Chapter(title, c.paras))
            continue
        pending = ""
        result.append(Chapter(title, c.paras))
    return [c for c in result if c.paras]


_CSS = """body { margin: 0; padding: 0; color: #000; }
p { margin: 0; text-indent: 1.2em; text-align: justify; }
p.first, h2 + p, h3 + p { text-indent: 0; }
h1, h2, h3 { text-align: left; page-break-after: avoid; font-weight: bold; }
h1 { font-size: 1.6em; margin: 1em 0; }
h2 { font-size: 1.35em; margin: 1.2em 0 0.6em; }
h3 { font-size: 1.1em; margin: 1em 0 0.4em; }
div.img { text-align: center; margin: 0.8em 0; page-break-inside: avoid; }
div.img img { max-width: 100%; height: auto; }
div.notes { margin-top: 2em; border-top: 1px solid #000; font-size: 0.85em; }
div.notes p { text-indent: 0; margin: 0.4em 0; text-align: left; }
"""


def _xhtml(title: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">\n'
        f"<head><meta charset=\"utf-8\"/><title>{html.escape(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        f"<body>\n{body}\n</body>\n</html>\n"
    )


def write_epub(dst: str, title: str, author: str, lang: str, chapters: list[Chapter], report: ReflowReport) -> None:
    book_id = f"urn:uuid:{uuid.uuid4()}"
    manifest, spine, nav_items, ncx_points = [], [], [], []
    files: dict[str, bytes] = {"OEBPS/style.css": _CSS.encode()}
    img_no = 0
    for i, ch in enumerate(chapters, start=1):
        parts = [f"<h1>{html.escape(ch.title)}</h1>"]
        first = True
        notes = [p for p in ch.paras if p.kind == "note"]
        for p in ch.paras:
            if p.kind == "note":
                continue
            if p.kind == "img":
                img_no += 1
                name = f"images/img{img_no:04d}.jpg"
                files[f"OEBPS/{name}"] = p.data
                manifest.append(f'<item id="img{img_no}" href="{name}" media-type="image/jpeg"/>')
                parts.append(f'<div class="img"><img src="{name}" alt=""/></div>')
            elif p.kind in ("h2", "h3"):
                if p.text.strip() != ch.title.strip():
                    parts.append(f"<{p.kind}>{html.escape(p.text)}</{p.kind}>")
                first = True
            else:
                cls = ' class="first"' if first else ""
                parts.append(f"<p{cls}>{html.escape(p.text)}</p>")
                report.paragraphs += 1
                report.text_chars += len(p.text)
                first = False
        if notes:
            parts.append('<div class="notes"><h3>Notes</h3>')
            parts += [f"<p>{html.escape(n.text)}</p>" for n in notes]
            parts.append("</div>")
        fname = f"ch{i:03d}.xhtml"
        files[f"OEBPS/{fname}"] = _xhtml(ch.title, "\n".join(parts)).encode()
        manifest.append(f'<item id="ch{i}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{i}"/>')
        nav_items.append(f'<li><a href="{fname}">{html.escape(ch.title)}</a></li>')
        ncx_points.append(
            f'<navPoint id="np{i}" playOrder="{i}"><navLabel><text>{html.escape(ch.title)}</text>'
            f'</navLabel><content src="{fname}"/></navPoint>'
        )
    report.chapters = len(chapters)

    files["OEBPS/nav.xhtml"] = _xhtml(
        "Contents", f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>{"".join(nav_items)}</ol></nav>'
    ).encode()
    files["OEBPS/toc.ncx"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        f'<head><meta name="dtb:uid" content="{book_id}"/></head>'
        f"<docTitle><text>{html.escape(title)}</text></docTitle>"
        f'<navMap>{"".join(ncx_points)}</navMap></ncx>'
    ).encode()
    files["OEBPS/content.opf"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="bookid">{book_id}</dc:identifier>\n'
        f"<dc:title>{html.escape(title)}</dc:title>\n"
        f"<dc:creator>{html.escape(author)}</dc:creator>\n"
        f"<dc:language>{lang}</dc:language>\n"
        '<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta>\n'
        "</metadata>\n<manifest>\n"
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>\n'
        '<item id="css" href="style.css" media-type="text/css"/>\n'
        + "\n".join(manifest)
        + '\n</manifest>\n<spine toc="ncx">\n'
        + "\n".join(spine)
        + "\n</spine>\n</package>\n"
    ).encode()
    files["META-INF/container.xml"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    ).encode()

    with zipfile.ZipFile(dst, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)


def reflow_pdf(src: str, dst: str, max_img: tuple[int, int], lang: str = "en") -> ReflowReport:
    doc = pymupdf.open(src)
    if doc.needs_pass:
        raise SystemExit(f"{src} is password protected; remove the password first.")
    report = ReflowReport()
    meta = doc.metadata or {}
    title = (meta.get("title") or "").strip() or os.path.splitext(os.path.basename(src))[0]
    author = (meta.get("author") or "").strip() or "Unknown"
    paras = extract(doc, max_img, report)
    write_epub(dst, title, author, lang, _chapters(doc, paras, title), report)
    return report
