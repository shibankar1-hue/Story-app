"""kindlefix: make EPUBs and PDFs look good on a black-and-white Kindle."""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .profiles import DEFAULT_DEVICE, DEVICES, screen_size


def _out_path(src: str, out: str | None, ext: str, many: bool) -> str:
    stem = os.path.splitext(os.path.basename(src))[0]
    name = f"{stem}.kindle{ext}"
    if out is None:
        return os.path.join(os.path.dirname(os.path.abspath(src)), name)
    if many or os.path.isdir(out):
        os.makedirs(out, exist_ok=True)
        return os.path.join(out, name)
    return out


def _size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n > 1024 * 1024 else f"{n / 1024:.0f} KB"


def _progress(done: int, total: int) -> None:
    sys.stderr.write(f"\r  page {done}/{total}")
    sys.stderr.flush()
    if done == total:
        sys.stderr.write("\n")


def _expand(paths: list[str], exts: tuple[str, ...]) -> list[str]:
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, _, names in os.walk(p):
                files += [
                    os.path.join(root, n)
                    for n in sorted(names)
                    if n.lower().endswith(exts) and ".kindle." not in n
                ]
        elif os.path.isfile(p):
            files.append(p)
        else:
            raise SystemExit(f"File not found: {p}")
    if not files:
        raise SystemExit("No matching files found.")
    return files


def cmd_epub(args) -> None:
    from .epub import fix_epub

    files = _expand(args.files, (".epub",))
    for f in files:
        dst = _out_path(f, args.output, ".epub", len(files) > 1)
        r = fix_epub(f, dst, screen_size(args.device), gamma=args.gamma, images=not args.no_images, lang=args.lang)
        print(f"{f} -> {dst}")
        print(
            f"  {r.html_files} pages and {r.css_files} stylesheets made high-contrast, "
            f"{r.images} images optimized for e-ink; {_size(r.bytes_before)} -> {_size(r.bytes_after)}"
            + ("; added missing language tag" if r.added_language else "")
        )


def cmd_pdf(args) -> None:
    from .pdf import PdfOptions, convert_pdf

    files = _expand(args.files, (".pdf",))
    for f in files:
        dst = _out_path(f, args.output, ".pdf", len(files) > 1)
        opts = PdfOptions(
            screen=screen_size(args.device, args.landscape),
            mode=args.mode,
            columns=args.columns,
            crop=not args.no_crop,
            gamma=args.gamma,
            bold=args.bold,
            first_page=args.first,
            last_page=args.last,
        )
        print(f"{f} -> {dst}")
        r = convert_pdf(f, dst, opts, progress=None if args.quiet else _progress)
        print(
            f"  {r.pages_in} pages in -> {r.pages_out} screen pages out"
            + (f"; {r.two_column_pages} two-column pages split" if r.two_column_pages else "")
            + (f"; {r.blank_pages} blank pages dropped" if r.blank_pages else "")
        )


def cmd_reflow(args) -> None:
    from .reflow import reflow_pdf

    files = _expand(args.files, (".pdf",))
    for f in files:
        dst = _out_path(f, args.output, ".epub", len(files) > 1)
        r = reflow_pdf(f, dst, screen_size(args.device), lang=args.lang)
        print(f"{f} -> {dst}")
        print(
            f"  {r.pages} pages -> {r.chapters} chapters, {r.paragraphs} paragraphs, {r.images} images; "
            f"{r.dropped_lines} header/footer lines removed"
        )
        if r.pages and r.text_chars / r.pages < 200:
            print(
                "  warning: very little text found. This looks like a scanned PDF; "
                "use 'kindlefix pdf' instead (or run OCR first)."
            )


def cmd_devices(_args) -> None:
    for name, (w, h, desc) in DEVICES.items():
        star = " (default)" if name == DEFAULT_DEVICE else ""
        print(f"  {name:<15} {w}x{h}  {desc}{star}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="kindlefix",
        description="Make EPUB and PDF books clear and readable on a black-and-white Kindle.",
    )
    ap.add_argument("--version", action="version", version=f"kindlefix {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, gamma):
        p.add_argument("files", nargs="+", help="files or folders")
        p.add_argument("-o", "--output", help="output file, or folder when converting several")
        p.add_argument("-d", "--device", default=DEFAULT_DEVICE, choices=list(DEVICES), help="your Kindle model (see 'kindlefix devices')")
        if gamma is not None:
            p.add_argument("--gamma", type=float, default=gamma, help=f"darkening of grey/thin text, 1.0 = none (default {gamma})")

    p = sub.add_parser("epub", help="fix faint, colored or invisible text and images in an EPUB")
    common(p, 1.3)
    p.add_argument("--no-images", action="store_true", help="leave pictures untouched")
    p.add_argument("--lang", default="en", help="language to set if the book has none (default en)")
    p.set_defaults(func=cmd_epub)

    p = sub.add_parser("pdf", help="crop, enlarge, split columns and sharpen a PDF for the Kindle screen")
    common(p, 1.6)
    p.add_argument("--mode", choices=["flow", "fit"], default="flow", help="flow: fill screen width, re-paginate (text); fit: one page per page (comics, slides)")
    p.add_argument("--columns", choices=["auto", "1", "2"], default="auto", help="split two-column layouts (default auto-detect)")
    p.add_argument("--landscape", action="store_true", help="make pages for reading with the Kindle turned sideways (even bigger text)")
    p.add_argument("--bold", action="store_true", help="thicken thin fonts")
    p.add_argument("--no-crop", action="store_true", help="keep the original margins")
    p.add_argument("--first", type=int, default=1, help="first page to convert")
    p.add_argument("--last", type=int, help="last page to convert")
    p.add_argument("-q", "--quiet", action="store_true")
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser("reflow", help="convert a text PDF into a reflowable EPUB (change font size on the Kindle)")
    common(p, None)
    p.add_argument("--lang", default="en", help="book language code (default en)")
    p.set_defaults(func=cmd_reflow)

    p = sub.add_parser("app", help="open Kindle Studio, the drag-and-drop app, in your browser")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    p.set_defaults(func=lambda a: __import__("kindlefix.app", fromlist=["serve"]).serve(a.port, not a.no_browser))

    p = sub.add_parser("devices", help="list Kindle models")
    p.set_defaults(func=cmd_devices)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
