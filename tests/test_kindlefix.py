"""Run with:  python -m unittest discover tests"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import zipfile

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import samples  # noqa: E402
from kindlefix import epub, imaging  # noqa: E402
from kindlefix.cli import main  # noqa: E402
from kindlefix.pdf import PdfOptions, analyze_page, convert_pdf  # noqa: E402
from kindlefix.reflow import reflow_pdf  # noqa: E402

SCREEN = (1264, 1680)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return os.path.join(self.dir, name)


class TestCss(unittest.TestCase):
    def test_colors_forced_black(self):
        out = epub.fix_css("h1{color:#4a90e2;border-color:red} p{color: rgb(1, 2, 3) !important}")
        self.assertIn("color:#000000", out)
        self.assertIn("border-color:red", out)  # borders are fine
        self.assertIn("color: #000000 !important", out)

    def test_backgrounds(self):
        out = epub.fix_css(".a{background-color:#333}.b{background:#000}.c{background:url(x.png) no-repeat}")
        self.assertIn("background-color:transparent", out)
        self.assertIn("background:transparent", out)
        self.assertIn("url(x.png)", out)

    def test_keeps_inherit_and_thin_weight(self):
        out = epub.fix_css("a{color:inherit} p{font-weight:300}")
        self.assertIn("color:inherit", out)
        self.assertIn("font-weight:normal", out)


class TestEpub(Base):
    def test_fix_epub(self):
        src, dst = self.path("c.epub"), self.path("c.kindle.epub")
        samples.colorful_epub(src)
        report = epub.fix_epub(src, dst, SCREEN)
        self.assertEqual(report.html_files, 1)
        self.assertEqual(report.css_files, 1)
        self.assertEqual(report.images, 1)
        self.assertTrue(report.added_language)
        with zipfile.ZipFile(dst) as z:
            self.assertEqual(z.namelist()[0], "mimetype")
            self.assertEqual(z.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
            css = z.read("OEBPS/style.css").decode()
            html = z.read("OEBPS/c1.xhtml").decode()
            opf = z.read("OEBPS/content.opf").decode()
            png = Image.open(io.BytesIO(z.read("OEBPS/diagram.png")))
        self.assertNotIn("#999999", css)
        self.assertNotIn("#4a90e2", css)
        self.assertNotIn("#88aaff", html)
        self.assertNotIn("opacity: 0.6", html)
        self.assertIn("added by kindlefix", html)
        self.assertIn("<dc:language>en</dc:language>", opf)
        # transparent background must become white, not black
        self.assertEqual(png.mode, "L")
        self.assertGreater(png.getpixel((150, 50)), 240)

    def test_language_kept(self):
        src, dst = self.path("c.epub"), self.path("c2.epub")
        samples.colorful_epub(src, with_language=True)
        self.assertFalse(epub.fix_epub(src, dst, SCREEN).added_language)


class TestImaging(unittest.TestCase):
    def test_darken_keeps_white(self):
        img = Image.new("L", (4, 1))
        img.putdata([255, 160, 100, 0])
        out = imaging.darken(img, 1.6)
        self.assertEqual(out.getpixel((0, 0)), 255)
        self.assertLess(out.getpixel((1, 0)), 160)
        self.assertEqual(out.getpixel((3, 0)), 0)


class TestPdf(Base):
    def test_two_columns_detected(self):
        src = self.path("paper.pdf")
        samples.two_column_pdf(src)
        doc = pymupdf.open(src)
        regions, two_col = analyze_page(doc[0], PdfOptions(screen=SCREEN))
        self.assertTrue(two_col)
        # title (full width) first, then left column, then right column
        self.assertEqual(len(regions), 3)
        self.assertLess(regions[1][0], regions[2][0])
        regions, two_col = analyze_page(doc[1], PdfOptions(screen=SCREEN))
        self.assertTrue(two_col)
        self.assertEqual(len(regions), 2)

    def test_single_column_not_split(self):
        src = self.path("novel.pdf")
        samples.novel_pdf(src)
        regions, two_col = analyze_page(pymupdf.open(src)[1], PdfOptions(screen=SCREEN))
        self.assertFalse(two_col)
        self.assertEqual(len(regions), 1)

    def test_flow_output(self):
        src, dst = self.path("paper.pdf"), self.path("paper.kindle.pdf")
        samples.two_column_pdf(src)
        report = convert_pdf(src, dst, PdfOptions(screen=SCREEN))
        out = pymupdf.open(dst)
        self.assertEqual(out.page_count, report.pages_out)
        self.assertGreater(report.pages_out, report.pages_in)  # text got bigger
        self.assertEqual(report.two_column_pages, 3)
        self.assertEqual([t[1] for t in out.get_toc()], ["Start", "Results"])
        pix = out[0].get_pixmap()
        self.assertGreater(pix.width, 0)

    def test_fit_output(self):
        src, dst = self.path("novel.pdf"), self.path("novel.kindle.pdf")
        samples.novel_pdf(src)
        report = convert_pdf(src, dst, PdfOptions(screen=SCREEN, mode="fit"))
        self.assertEqual(report.pages_out, report.pages_in)


class TestReflow(Base):
    def test_reflow(self):
        src, dst = self.path("novel.pdf"), self.path("novel.epub")
        samples.novel_pdf(src)
        report = reflow_pdf(src, dst, SCREEN)
        self.assertEqual(report.chapters, 3)
        self.assertGreater(report.dropped_lines, 0)
        with zipfile.ZipFile(dst) as z:
            text = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
        self.assertNotIn("THE SAMPLE NOVEL", text)  # running header removed
        self.assertIn("<h1>Chapter 2</h1>", text)
        self.assertIn("another page", text)  # hyphenation repaired
        self.assertIn("story goes on", text)
        # footnote moved out of the running text into a Notes section
        self.assertIn('<div class="notes">', text)
        self.assertEqual(text.count("A footnote about the lazy dog."), 1)
        self.assertLess(text.index("lazy dog while"), text.index("A footnote about"))


class TestCli(Base):
    def test_cli_epub_and_pdf(self):
        samples.colorful_epub(self.path("a.epub"))
        samples.two_column_pdf(self.path("b.pdf"))
        main(["epub", self.path("a.epub")])
        main(["pdf", "-q", "--device", "basic", self.path("b.pdf")])
        main(["reflow", self.path("b.pdf"), "-o", self.path("b.epub")])
        self.assertTrue(os.path.exists(self.path("a.kindle.epub")))
        self.assertTrue(os.path.exists(self.path("b.kindle.pdf")))
        self.assertTrue(os.path.exists(self.path("b.epub")))


if __name__ == "__main__":
    unittest.main()


class TestApp(Base):
    def test_convert_over_http(self):
        import json
        import threading
        import time
        import urllib.request
        from http.server import ThreadingHTTPServer

        from kindlefix import app

        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            self.assertIn(b"Kindle Studio", urllib.request.urlopen(base + "/").read())
            samples.colorful_epub(self.path("a.epub"))
            with open(self.path("a.epub"), "rb") as f:
                req = urllib.request.Request(base + "/api/convert?name=a.epub&device=basic", data=f.read(), method="POST")
            job = json.loads(urllib.request.urlopen(req).read())["id"]
            for _ in range(100):
                st = json.loads(urllib.request.urlopen(f"{base}/api/jobs/{job}").read())
                if st["state"] != "working":
                    break
                time.sleep(0.1)
            self.assertEqual(st["state"], "done", st["status"])
            self.assertEqual(st["action"], "epub")
            self.assertTrue(st["preview"]["after"].startswith("data:image/png"))
            data = urllib.request.urlopen(f"{base}/download/{job}").read()
            self.assertTrue(data.startswith(b"PK"))
            # other websites must not be able to drive the local app
            bad = urllib.request.Request(base + "/api/convert?name=a.epub", data=b"x", method="POST", headers={"Origin": "http://evil.example"})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(bad)
        finally:
            srv.shutdown()
