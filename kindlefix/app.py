"""Kindle Studio: a local, drag-and-drop app for kindlefix.

Run `kindlefix app`. It starts a small web server on your own computer
(127.0.0.1 only, nothing is uploaded anywhere) and opens it in your browser.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import tempfile
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, quote, urlparse

from .profiles import DEFAULT_DEVICE, DEVICES, LABELS, screen_size

MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB
WORK = tempfile.mkdtemp(prefix="kindle-studio-")
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


# --------------------------------------------------------------------------- previews


def _png_b64(img, max_h: int = 900) -> str:
    from PIL import Image

    if img.height > max_h:
        img = img.resize((round(img.width * max_h / img.height), max_h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _page_image(path: str, index: int = 0, epub_size: tuple[int, int] | None = None):
    import pymupdf
    from PIL import Image

    doc = pymupdf.open(path)
    if epub_size and doc.is_reflowable:
        # Lay out like a Kindle screen, at roughly a Kindle's default font size.
        doc.layout(width=epub_size[0] / 3, height=epub_size[1] / 3, fontsize=10)
    if doc.page_count == 0:
        return None
    index = min(index, doc.page_count - 1)
    # Skip near-empty pages (covers, blank pages) for a more telling preview.
    for i in range(index, min(doc.page_count, index + 6)):
        if len(doc[i].get_text().strip()) > 80:
            index = i
            break
    page = doc[index]
    zoom = 900 / page.rect.height
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _previews(src: str, dst: str, kind: str, screen: tuple[int, int]) -> dict:
    try:
        before = _page_image(src, 0, screen if kind != "pdf" else None)
        after = _page_image(dst, 0, screen if kind != "pdf" else None)
        if before is None or after is None:
            return {}
        if kind in ("pdf", "reflow"):
            # Show the original page as it would appear on the Kindle screen.
            from PIL import Image

            w, h = screen
            canvas = Image.new("RGB", (w, h), "white")
            b = before.copy()
            b.thumbnail((w, h), Image.LANCZOS)
            canvas.paste(b, ((w - b.width) // 2, (h - b.height) // 2))
            before = canvas
        before = before.convert("L")  # what the e-ink screen really shows
        after = after.convert("L")
        # Same frame size for the comparison slider.
        target = (min(before.width, after.width, 700), 0)
        from PIL import Image

        def frame(img):
            w = target[0]
            return img.resize((w, round(img.height * w / img.width)), Image.LANCZOS)

        return {"before": _png_b64(frame(before)), "after": _png_b64(frame(after))}
    except Exception:
        return {}


# --------------------------------------------------------------------------- jobs


def _smart_choice(src: str) -> str:
    """Pick the best conversion, the way a pro reader would."""
    if src.lower().endswith(".epub"):
        return "epub"
    import pymupdf

    from .pdf import PdfOptions, analyze_page

    doc = pymupdf.open(src)
    sample = [doc[i] for i in range(0, doc.page_count, max(1, doc.page_count // 8))][:8]
    chars = sum(len(p.get_text().strip()) for p in sample) / max(1, len(sample))
    images = sum(len(p.get_images()) for p in sample) / max(1, len(sample))
    two_col = sum(analyze_page(p, PdfOptions(screen=(1264, 1680)))[1] for p in sample)
    if chars > 600 and images < 1 and two_col == 0:
        return "reflow"  # plain text book: a real EPUB is best
    if chars < 100 and images >= 1:
        return "fit"  # comics, scans of pictures, slides
    return "pdf"


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} KB"


def _run_job(job_id: str) -> None:
    job = JOBS[job_id]
    try:
        src, opts = job["src"], job["opts"]
        device = opts.get("device", DEFAULT_DEVICE)
        landscape = opts.get("landscape") == "1"
        gamma_boost = {"soft": -0.2, "normal": 0.0, "strong": 0.4}.get(opts.get("contrast", "normal"), 0.0)
        action = opts.get("action", "auto")
        if action == "auto":
            job["status"] = "Analysing layout…"
            action = _smart_choice(src)
        job["action"] = action
        stem = os.path.splitext(job["name"])[0]

        if action == "epub":
            from .epub import fix_epub

            dst = os.path.join(job["dir"], f"{stem}.kindle.epub")
            job["status"] = "Improving contrast…"
            r = fix_epub(src, dst, screen_size(device), gamma=1.3 + gamma_boost)
            job["summary"] = [
                f"{_n(r.html_files, 'chapter')} made high-contrast",
                f"{_n(r.images, 'image')} tuned for e-ink",
                f"{_mb(r.bytes_before)} → {_mb(r.bytes_after)}",
            ] + (["Added missing language tag (fixes Send to Kindle errors)"] if r.added_language else [])
            kind = "epub"
        elif action == "reflow":
            from .reflow import reflow_pdf

            dst = os.path.join(job["dir"], f"{stem}.kindle.epub")
            job["status"] = "Rebuilding as a reflowable book…"
            r = reflow_pdf(src, dst, screen_size(device))
            job["summary"] = [
                f"{_n(r.pages, 'page')} → {_n(r.chapters, 'chapter')}",
                f"{_n(r.paragraphs, 'paragraph')} rejoined",
                f"{r.dropped_lines} headers & page numbers removed",
            ]
            kind = "reflow"
        else:
            from .pdf import PdfOptions, convert_pdf

            dst = os.path.join(job["dir"], f"{stem}.kindle.pdf")
            o = PdfOptions(
                screen=screen_size(device, landscape),
                mode="fit" if action == "fit" else "flow",
                columns=opts.get("columns", "auto"),
                gamma=1.6 + gamma_boost,
                bold=opts.get("bold") == "1",
            )

            def progress(done, total):
                job["progress"] = done / total
                job["status"] = f"Page {done} of {total}"

            r = convert_pdf(src, dst, o, progress=progress)
            job["summary"] = [f"{_n(r.pages_in, 'page')} → {_n(r.pages_out, 'screen page')}"]
            if r.two_column_pages:
                job["summary"].append(f"{r.two_column_pages} two-column pages put in reading order")
            if r.blank_pages:
                job["summary"].append(f"{r.blank_pages} blank pages removed")
            kind = "pdf"

        job["status"] = "Preparing preview…"
        job["preview"] = _previews(src, dst, kind, screen_size(device, landscape and kind == "pdf"))
        job["output"] = dst
        job["output_name"] = os.path.basename(dst)
        job["size"] = os.path.getsize(dst)
        job["progress"] = 1.0
        job["state"] = "done"
        job["status"] = "Ready"
    except SystemExit as e:
        job.update(state="error", status=str(e))
    except Exception as e:  # pragma: no cover - surfaced in the UI
        job.update(state="error", status=f"Could not convert this file: {e}")


# --------------------------------------------------------------------------- http


class Handler(BaseHTTPRequestHandler):
    server_version = "KindleStudio"

    def log_message(self, *args):  # keep the terminal quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _same_origin(self) -> bool:
        """Only accept writes from the app's own page (no other website can drive it)."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        return origin is None or urlparse(origin).netloc == host

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            html = resources.files("kindlefix").joinpath("web/index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
        elif url.path == "/api/devices":
            self._json(
                {
                    "default": DEFAULT_DEVICE,
                    "devices": [
                        {"id": k, "size": [w, h], "name": d, "label": LABELS[k][0], "sub": LABELS[k][1], "inches": LABELS[k][2]}
                        for k, (w, h, d) in DEVICES.items()
                    ],
                }
            )
        elif url.path.startswith("/api/jobs/"):
            job = JOBS.get(url.path.rsplit("/", 1)[-1])
            if not job:
                return self._json({"error": "not found"}, 404)
            keys = ("state", "status", "progress", "summary", "preview", "output_name", "size", "action", "name")
            self._json({k: job.get(k) for k in keys})
        elif url.path.startswith("/download/"):
            job = JOBS.get(url.path.rsplit("/", 1)[-1])
            if not job or job.get("state") != "done":
                return self._json({"error": "not ready"}, 404)
            with open(job["output"], "rb") as f:
                data = f.read()
            ctype = "application/epub+zip" if job["output"].endswith(".epub") else "application/pdf"
            self._send(200, data, ctype, {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(job['output_name'])}"})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/api/convert" or not self._same_origin():
            return self._json({"error": "forbidden"}, 403)
        opts = {k: v[0] for k, v in parse_qs(url.query).items()}
        name = os.path.basename(opts.get("name", "book")) or "book"
        if not name.lower().endswith((".epub", ".pdf")):
            return self._json({"error": "Only EPUB and PDF files are supported."}, 400)
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > MAX_UPLOAD:
            return self._json({"error": "File is empty or too large."}, 400)
        job_id = uuid.uuid4().hex
        job_dir = os.path.join(WORK, job_id)
        os.makedirs(job_dir)
        src = os.path.join(job_dir, "source" + os.path.splitext(name)[1].lower())
        remaining = length
        with open(src, "wb") as f:
            while remaining:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        with LOCK:
            JOBS[job_id] = {
                "name": name, "src": src, "dir": job_dir, "opts": opts,
                "state": "working", "status": "Starting…", "progress": 0.0,
            }
        threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
        self._json({"id": job_id})


def serve(port: int = 8765, open_browser: bool = True) -> None:
    for p in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    else:
        raise SystemExit("No free port found.")
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"Kindle Studio is running at {url}  (press Ctrl+C to quit)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
