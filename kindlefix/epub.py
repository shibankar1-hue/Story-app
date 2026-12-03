"""Make an EPUB readable on a black-and-white Kindle.

What goes wrong with many EPUBs on e-ink, and what this fixes:

* Colored or light-grey text (headings, links, "tip" boxes) becomes faint grey
  -> every text color is forced to black.
* Colored or dark background boxes hide the text
  -> background colors are removed (background images are kept).
* Thin font weights (100-300), text-shadow and opacity look washed out
  -> normal weight, no shadow, full opacity.
* Transparent PNG diagrams turn into black boxes, color photos lose contrast
  -> images are flattened onto white, converted to greyscale, contrast
     enhanced and shrunk to the screen size (smaller file, too).
* Images and tables wider than the screen are cut off
  -> max-width: 100%.
* Send-to-Kindle rejects books with no language set
  -> a <dc:language> is added when missing.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field

from PIL import Image

from . import imaging

INJECTED_CSS = """
/* added by kindlefix: high-contrast text for e-ink */
html, body, p, div, span, li, td, th, h1, h2, h3, h4, h5, h6, a, em, strong,
i, b, u, blockquote, code, pre, kbd, samp, small, sup, sub, dt, dd, figcaption,
caption, label, cite, q, abbr, mark, ins, del, section, article, aside, header,
footer, nav, table, tr, thead, tbody, tfoot {
  color: #000000 !important;
  -webkit-text-fill-color: #000000 !important;
  text-shadow: none !important;
  opacity: 1 !important;
  background-color: transparent !important;
}
img, svg, video, table { max-width: 100% !important; }
img { height: auto; }
pre, code { white-space: pre-wrap; word-wrap: break-word; }
"""

_KEEP_COLOR = {"inherit", "initial", "unset", "currentcolor", "revert", "transparent"}

_DECL_VALUE = r"([^;}\"']+)"
_COLOR_RE = re.compile(r"(?<![-\w])(color\s*:\s*)" + _DECL_VALUE, re.I)
_FILL_RE = re.compile(r"(-webkit-text-fill-color\s*:\s*)" + _DECL_VALUE, re.I)
_BGCOLOR_RE = re.compile(r"(background-color\s*:\s*)" + _DECL_VALUE, re.I)
_BG_RE = re.compile(r"(?<![-\w])(background\s*:\s*)" + _DECL_VALUE, re.I)
_SHADOW_RE = re.compile(r"(text-shadow\s*:\s*)" + _DECL_VALUE, re.I)
_OPACITY_RE = re.compile(r"(?<![-\w])(opacity\s*:\s*)" + _DECL_VALUE, re.I)
_WEIGHT_RE = re.compile(r"(font-weight\s*:\s*)(100|200|300|lighter)\b", re.I)

_STYLE_ATTR_RE = re.compile(r"""(\sstyle\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_STYLE_TAG_RE = re.compile(r"(<style\b[^>]*>)(.*?)(</style\s*>)", re.I | re.S)
_TAG_RE = re.compile(r"<[a-zA-Z][^<>]*>")
_COLOR_ATTR_RE = re.compile(r"""\s(?:bgcolor|color)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_HEAD_END_RE = re.compile(r"</head\s*>", re.I)

_IMAGE_EXT = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".gif": "GIF", ".webp": "WEBP"}
_HTML_EXT = {".html", ".htm", ".xhtml", ".xml"}


@dataclass
class EpubReport:
    css_files: int = 0
    html_files: int = 0
    images: int = 0
    images_skipped: int = 0
    added_language: bool = False
    bytes_before: int = 0
    bytes_after: int = 0
    notes: list[str] = field(default_factory=list)


def _important(value: str) -> str:
    return " !important" if "!important" in value.lower() else ""


def fix_css(css: str) -> str:
    """Rewrite declarations that make text faint on e-ink."""

    def color(m: re.Match) -> str:
        value = m.group(2).strip()
        if value.lower().replace(" !important", "") in _KEEP_COLOR:
            return m.group(0)
        return m.group(1) + "#000000" + _important(value)

    def bg(m: re.Match) -> str:
        value = m.group(2)
        if "url(" in value.lower():
            return m.group(0)  # keep background images
        return m.group(1) + "transparent" + _important(value)

    css = _COLOR_RE.sub(color, css)
    css = _FILL_RE.sub(lambda m: m.group(1) + "#000000" + _important(m.group(2)), css)
    css = _BGCOLOR_RE.sub(lambda m: m.group(1) + "transparent" + _important(m.group(2)), css)
    css = _BG_RE.sub(bg, css)
    css = _SHADOW_RE.sub(lambda m: m.group(1) + "none", css)
    css = _OPACITY_RE.sub(lambda m: m.group(1) + "1", css)
    css = _WEIGHT_RE.sub(lambda m: m.group(1) + "normal", css)
    return css


def fix_html(html: str, inject: bool = True) -> str:
    html = _STYLE_TAG_RE.sub(lambda m: m.group(1) + fix_css(m.group(2)) + m.group(3), html)
    html = _STYLE_ATTR_RE.sub(
        lambda m: m.group(1) + m.group(2) + fix_css(m.group(3)) + m.group(2), html
    )
    html = _TAG_RE.sub(lambda m: _COLOR_ATTR_RE.sub("", m.group(0)), html)
    if inject and "added by kindlefix" not in html:
        html, n = _HEAD_END_RE.subn(
            lambda m: f'<style type="text/css">{INJECTED_CSS}</style>\n' + m.group(0),
            html,
            count=1,
        )
    return html


def fix_image(data: bytes, ext: str, max_size: tuple[int, int], gamma: float) -> bytes | None:
    fmt = _IMAGE_EXT[ext]
    try:
        img = Image.open(io.BytesIO(data))
        if getattr(img, "is_animated", False):
            return None
        img.load()
    except Exception:
        return None
    if img.width < 48 or img.height < 48:
        return None  # icons, bullets: leave alone
    out = imaging.enhance(img, gamma=gamma, sharpen=False, quantize=False)
    out = imaging.fit_within(out, *max_size)
    buf = io.BytesIO()
    if fmt == "JPEG":
        out.save(buf, "JPEG", quality=85, optimize=True)
    elif fmt == "PNG":
        out.save(buf, "PNG", optimize=True)
    else:
        out.save(buf, fmt)
    result = buf.getvalue()
    # Do not make files bigger for no visible gain.
    if len(result) > len(data) * 1.5 and img.mode == "L":
        return None
    return result


def _ensure_language(opf: str, lang: str) -> tuple[str, bool]:
    if re.search(r"<dc:language\b[^>]*>\s*\S", opf, re.I):
        return opf, False
    opf = re.sub(r"<dc:language\b[^>]*/>|<dc:language\b[^>]*>\s*</dc:language>", "", opf, flags=re.I)
    new, n = re.subn(
        r"(<(?:opf:)?metadata\b[^>]*>)",
        lambda m: m.group(1) + f"\n    <dc:language>{lang}</dc:language>",
        opf,
        count=1,
        flags=re.I,
    )
    return (new, True) if n else (opf, False)


def _decode(data: bytes) -> tuple[str, str]:
    for enc in ("utf-8", "utf-16", "cp1252"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def fix_epub(
    src: str,
    dst: str,
    device_size: tuple[int, int],
    gamma: float = 1.3,
    images: bool = True,
    lang: str = "en",
) -> EpubReport:
    report = EpubReport()
    with zipfile.ZipFile(src) as zin:
        names = zin.namelist()
        if "META-INF/container.xml" not in names:
            raise SystemExit(f"{src}: not a valid EPUB (META-INF/container.xml missing)")
        with zipfile.ZipFile(dst, "w") as zout:
            # The EPUB spec requires 'mimetype' first and uncompressed.
            zout.writestr(
                zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED
            )
            for info in zin.infolist():
                name = info.filename
                if name == "mimetype" or name.endswith("/"):
                    continue
                data = zin.read(name)
                report.bytes_before += len(data)
                ext = posixpath.splitext(name.lower())[1]

                if ext == ".css":
                    text, enc = _decode(data)
                    data = fix_css(text).encode(enc)
                    report.css_files += 1
                elif ext in _HTML_EXT and name != "META-INF/container.xml":
                    text, enc = _decode(data)
                    if "<html" in text[:2000].lower():
                        data = fix_html(text).encode(enc)
                        report.html_files += 1
                elif ext == ".opf":
                    text, enc = _decode(data)
                    text, added = _ensure_language(text, lang)
                    report.added_language = report.added_language or added
                    data = text.encode(enc)
                elif images and ext in _IMAGE_EXT:
                    fixed = fix_image(data, ext, device_size, gamma)
                    if fixed is None:
                        report.images_skipped += 1
                    else:
                        data = fixed
                        report.images += 1

                report.bytes_after += len(data)
                zi = zipfile.ZipInfo(name, date_time=info.date_time)
                zi.external_attr = info.external_attr
                zout.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED)
    return report
