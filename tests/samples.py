"""Build small sample books that show the typical e-ink problems."""

from __future__ import annotations

import io
import zipfile

import pymupdf
from PIL import Image, ImageDraw

LOREM = (
    "The quick brown fox jumps over the lazy dog while the reader turns another page. "
    "E-ink screens show only shades of grey, so faint text and colors can disappear. "
    "Margins, tiny fonts and narrow columns make printed layouts hard to read on a small device. "
)


def two_column_pdf(path: str, pages: int = 3) -> None:
    """A4 two-column paper with a full-width title and light grey body text."""
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page(width=595, height=842)
        y = 60
        if n == 0:
            page.insert_textbox((60, 50, 535, 100), "A Study of Readable Layouts", fontsize=20, align=1)
            y = 110
        grey = (0.55, 0.55, 0.55)
        text = (LOREM * 9).strip()
        page.insert_textbox((60, y, 290, 780), text, fontsize=9, color=grey)
        page.insert_textbox((305, y, 535, 780), text, fontsize=9, color=grey)
        page.insert_text((290, 815), str(n + 1), fontsize=8)
    doc.set_toc([[1, "Start", 1], [1, "Results", 2]])
    doc.save(path)


def novel_pdf(path: str, chapters: int = 3) -> None:
    """Single-column book with running headers, page numbers and an outline."""
    doc = pymupdf.open()
    toc = []
    page_no = 0
    for c in range(1, chapters + 1):
        for part in range(2):
            page = doc.new_page(width=432, height=648)
            page_no += 1
            page.insert_text((150, 30), "THE SAMPLE NOVEL", fontsize=8)
            page.insert_text((210, 625), str(page_no), fontsize=8)
            y = 60
            if part == 0:
                page.insert_text((50, 90), f"Chapter {c}", fontsize=22)
                toc.append([1, f"Chapter {c}", page_no])
                y = 120
            body = (LOREM * 6).replace("another page", "an-\nother page") if part else LOREM * 6
            # end the first page mid-sentence so the paragraph continues on the next page
            body = body.strip() + (" and so the story goes on" if part == 0 else "")
            page.insert_textbox((50, y, 382, 540), body, fontsize=11)
            if c == 1 and part == 1:
                page.insert_text((50, 575), "1 A footnote about the lazy dog.", fontsize=8)
    doc.set_toc(toc)
    doc.set_metadata({"title": "The Sample Novel", "author": "A. Writer"})
    doc.save(path)


def _transparent_png() -> bytes:
    img = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((20, 20, 280, 180), outline=(0, 0, 0, 255), width=4)
    d.text((60, 90), "diagram", fill=(0, 0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def colorful_epub(path: str, with_language: bool = False) -> None:
    css = (
        "body { color: #999999; font-weight: 300; }\n"
        "h1 { color: #4a90e2; text-shadow: 1px 1px 2px #ccc; }\n"
        ".tip { background-color: #333; color: white; border-color: red; }\n"
        ".hero { background: url(img.png) no-repeat; }\n"
        "a { color: inherit; }\n"
    )
    xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml">'
        '<head><title>C1</title><link rel="stylesheet" href="style.css"/></head><body>'
        '<h1>Chapter One</h1><p style="color: #aaa; opacity: 0.6">Faint text.</p>'
        '<p><font color="#88aaff">Old colored font tag.</font></p>'
        '<div class="tip">White text on a dark box.</div><img src="diagram.png" alt=""/>'
        "</body></html>"
    )
    lang = "<dc:language>en</dc:language>" if with_language else ""
    opf = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Colorful</dc:title>'
        f'<dc:identifier id="id">x</dc:identifier>{lang}</metadata>'
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="css" href="style.css" media-type="text/css"/>'
        '<item id="img" href="diagram.png" media-type="image/png"/></manifest>'
        '<spine><itemref idref="c1"/></spine></package>'
    )
    container = (
        '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/style.css", css)
        z.writestr("OEBPS/c1.xhtml", xhtml)
        z.writestr("OEBPS/diagram.png", _transparent_png())
