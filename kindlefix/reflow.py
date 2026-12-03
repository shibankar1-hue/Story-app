"""Turn a text-based PDF into a reflowable EPUB.

Once a PDF is an EPUB, the Kindle can change font, size, margins and line
spacing like any store-bought book. Works for PDFs that contain real text
(novels, reports, most e-books). Scanned PDFs have only pictures of text:
use `kindlefix pdf` for those instead.

The conversion:
* drops running headers, footers and page numbers (lines repeated on many pages)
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
_SENTENCE_END = tuple('.!?:;"”’)]')


@dataclass
class Para:
    text: str
    kind: str = "p"  # p | h2 | h3 | img
    data: bytes | None = None


@dataclass
class Chapter:
    title: str
    paras: list[Para] = field(default_factory=list)


@dataclass
class ReflowReport:
    pages: int = 0
    chapters: int = 0
    paragraphs: int = 0
    images: int = 0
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
    return _DIGITS.sub("#", text.strip().lower())


def _join(a: str, b: str) -> str:
    if not a:
        return b
    if a.endswith("-") and b[:1].islower() and len(a) > 1 and a[-2].isalpha():
        return a[:-1] + b
    if a.endswith("­"):
        return a[:-1] + b
    return a + " " + b


def _repeated_lines(doc: pymupdf.Document) -> set[str]:
    """Header/footer lines: text in the top or bottom 8% that repeats across pages."""
    counts: Counter[str] = Counter()
    n = doc.page_count
    for page in doc:
        h = page.rect.height
        seen = set()
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for line in b["lines"]:
                y0, y1 = line["bbox"][1], line["bbox"][3]
                if y1 < h * 0.08 or y0 > h * 0.92:
                    seen.add(_norm(_line_text(line)))
        counts.update(seen)
    limit = max(3, n * 0.25)
    repeated = {t for t, c in counts.items() if c >= limit}
    repeated.add("#")  # bare page numbers
    return repeated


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


def extract(doc: pymupdf.Document, max_img: tuple[int, int], report: ReflowReport) -> list[tuple[int, Para]]:
    """All paragraphs with the (1-based) page they start on."""
    repeated = _repeated_lines(doc)

    # Body text size = the most common size by amount of text.
    size_chars: Counter[float] = Counter()
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            if b["type"] == 0:
                for line in b["lines"]:
                    for s in line["spans"]:
                        size_chars[round(s["size"], 1)] += len(s["text"].strip())
    body = size_chars.most_common(1)[0][0] if size_chars else 11.0

    out: list[tuple[int, Para]] = []
    for pno, page in enumerate(doc, start=1):
        report.pages += 1
        h = page.rect.height
        blocks = page.get_text("dict", sort=True)["blocks"]
        for b in blocks:
            if b["type"] == 1:
                data = _image_bytes(b, max_img)
                if data:
                    out.append((pno, Para("", "img", data)))
                    report.images += 1
                continue
            text, kind, prev_bottom, line_h = "", "p", None, None
            for line in b["lines"]:
                t = _line_text(line)
                if not t:
                    continue
                y0, y1 = line["bbox"][1], line["bbox"][3]
                edge = y1 < h * 0.08 or y0 > h * 0.92
                if edge and _norm(t) in repeated:
                    report.dropped_lines += 1
                    continue
                size = _line_size(line)
                lkind = "p"
                if size >= body * 1.45:
                    lkind = "h2"
                elif size >= body * 1.15 or (_line_bold(line) and len(t) < 80 and size >= body * 0.95):
                    lkind = "h3"
                # Big vertical jump inside one block = new paragraph.
                new_para = (
                    lkind != kind
                    or (prev_bottom is not None and line_h and y0 - prev_bottom > line_h * 0.8)
                )
                if text and new_para:
                    out.append((pno, Para(text, kind)))
                    text = ""
                kind = lkind
                text = _join(text, t)
                line_h = (y1 - y0) or line_h
                prev_bottom = y1
            if text:
                out.append((pno, Para(text, kind)))

    # Re-join paragraphs that were split by a page or column break.
    merged: list[tuple[int, Para]] = []
    for pno, p in out:
        if (
            merged
            and p.kind == "p"
            and merged[-1][1].kind == "p"
            and not merged[-1][1].text.endswith(_SENTENCE_END)
            and p.text[:1].islower()
        ):
            prev_pno, prev = merged[-1]
            merged[-1] = (prev_pno, Para(_join(prev.text, p.text)))
        else:
            merged.append((pno, p))
    return merged


def _chapters(doc: pymupdf.Document, paras: list[tuple[int, Para]], title: str) -> list[Chapter]:
    toc = [(lvl, t.strip(), pg) for lvl, t, pg in doc.get_toc() if pg > 0 and t.strip()]
    top = min((lvl for lvl, _, _ in toc), default=1)
    starts = [(pg, t) for lvl, t, pg in toc if lvl == top]
    chapters: list[Chapter] = []
    if len(starts) >= 2:
        starts.sort()
        chapters.append(Chapter(title))
        idx = 0
        for pno, p in paras:
            while idx < len(starts) and pno >= starts[idx][0]:
                chapters.append(Chapter(starts[idx][1]))
                idx += 1
            chapters[-1].paras.append(p)
    else:
        # No outline: start a chapter at each big heading, else every 15 pages.
        chapters.append(Chapter(title))
        last_split = 1
        for pno, p in paras:
            big = p.kind == "h2" and len(p.text) < 120
            if (big and chapters[-1].paras) or (pno - last_split >= 15 and p.kind != "p"):
                chapters.append(Chapter(p.text if big else f"Pages {pno}–"))
                last_split = pno
            chapters[-1].paras.append(p)
    return [c for c in chapters if c.paras]


_CSS = """body { margin: 0; padding: 0; color: #000; }
p { margin: 0; text-indent: 1.2em; text-align: justify; }
p.first, h2 + p, h3 + p { text-indent: 0; }
h1, h2, h3 { text-align: left; page-break-after: avoid; font-weight: bold; }
h1 { font-size: 1.6em; margin: 1em 0; }
h2 { font-size: 1.35em; margin: 1.2em 0 0.6em; }
h3 { font-size: 1.1em; margin: 1em 0 0.4em; }
div.img { text-align: center; margin: 0.8em 0; page-break-inside: avoid; }
div.img img { max-width: 100%; height: auto; }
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
        for p in ch.paras:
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
