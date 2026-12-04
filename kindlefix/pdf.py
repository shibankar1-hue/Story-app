"""Re-layout a PDF so it is readable on a 6-7" e-ink screen.

A normal A4/Letter page shrunk onto a Kindle makes 11 pt text about 6 pt:
the main reason PDFs are "not properly visible". Two layouts are offered:

flow (default)
    Margins are cropped, two-column pages are split into their columns (in
    reading order), each column is scaled to the full screen width, and the
    result is cut into screen-sized pages at the gaps between lines, so no
    line of text is sliced in half. Text ends up 1.5-2.5x larger.

fit
    One output page per input page: margins cropped, page scaled to fill the
    screen. Best for comics, slides, picture books and maps.

Both apply e-ink clean-up: greyscale, contrast stretch, darker mid-tones for
thin/grey fonts, optional bolding, and 16-level quantization.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pymupdf
from PIL import Image, ImageFilter

from . import imaging

DETECT_ZOOM = 100 / 72  # 100 dpi analysis render
MAX_RENDER_PIXELS = 60_000_000


@dataclass
class PdfOptions:
    screen: tuple[int, int]
    mode: str = "flow"  # flow | fit
    columns: str = "auto"  # auto | 1 | 2
    crop: bool = True
    gamma: float = 1.6
    bold: bool = False
    threshold: int = 210  # what counts as "ink" when finding margins/gaps
    first_page: int = 1
    last_page: int | None = None
    running: frozenset = frozenset()  # normalized running-header texts (filled in by convert_pdf)


@dataclass
class PdfReport:
    pages_in: int = 0
    pages_out: int = 0
    two_column_pages: int = 0
    blank_pages: int = 0


Box = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points (displayed page)


# --------------------------------------------------------------------------- analysis


def _render_gray(page: pymupdf.Page, zoom: float) -> Image.Image:
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def _coverage_profile(mask: Image.Image) -> list[float]:
    """For each pixel column: share of the text height (line bands) that has ink there.

    Counting per line band instead of per pixel means a one-line heading that
    crosses the gutter barely registers, while real text columns score high.
    """
    w = mask.width
    total = 0
    acc = [0.0] * w
    for y0, y1 in _bands(mask):
        h = y1 - y0
        row = mask.crop((0, y0, w, y1)).resize((w, 1), Image.BOX).tobytes()
        for x, v in enumerate(row):
            if v:
                acc[x] += h
        total += h
    return [a / total for a in acc] if total else acc


def _find_gutter(mask: Image.Image) -> tuple[int, int] | None:
    """Locate the blank vertical strip between two text columns.

    Looks in the middle 30-70% of the width for a run of columns that are
    (almost) empty across the text, flanked on both sides by real text.
    Returns (x0, x1) in mask px.
    """
    w = mask.width
    if w < 50:
        return None
    prof = _coverage_profile(mask)
    lo, hi = int(w * 0.3), int(w * 0.7)
    left_mean = sum(prof[: int(w * 0.25)]) / max(1, int(w * 0.25))
    right_mean = sum(prof[int(w * 0.75):]) / max(1, w - int(w * 0.75))
    if min(left_mean, right_mean) < 0.3 or min(left_mean, right_mean) < 0.5 * max(left_mean, right_mean):
        return None
    # Headings, abstracts and wide figures may cross the gutter: allow some.
    runs = _runs(prof, lo, hi, 0.15)
    runs = [r for r in runs if r[1] - r[0] >= max(3, int(w * 0.025))]  # wider than a word space
    if not runs:
        return None
    g0, g1 = max(runs, key=lambda r: r[1] - r[0])
    # Narrow to the emptiest core so ragged line ends are not counted as crossing.
    floor = min(prof[g0:g1]) + 0.02
    core = max(_runs(prof, g0, g1, floor), key=lambda r: r[1] - r[0])
    return core


def _runs(prof: list[float], lo: int, hi: int, limit: float) -> list[tuple[int, int]]:
    """Runs [x0, x1) within lo..hi where prof <= limit."""
    runs, start = [], None
    for x in range(lo, hi + 1):
        ok = x < hi and prof[x] <= limit
        if ok and start is None:
            start = x
        elif not ok and start is not None:
            runs.append((start, x))
            start = None
    return runs


def _bands(mask: Image.Image) -> list[tuple[int, int]]:
    """Horizontal runs of rows containing ink, split at fully blank rows."""
    rows = imaging.row_profile(mask)
    bands, start = [], None
    for y, v in enumerate(rows + [0.0]):
        if v > 0 and start is None:
            start = y
        elif v == 0 and start is not None:
            bands.append((start, y))
            start = None
    return bands


def _band_crosses(band: Image.Image, g0: int, g1: int) -> bool:
    """True if this strip of text runs across the gutter (e.g. a centred title).

    It does not cross if it has a gap at the gutter at least as wide as a
    real column gap; a mere word space does not count.
    """
    w = band.width
    presence = [1.0 if v else 0.0 for v in band.resize((w, 1), Image.BOX).tobytes()]
    min_gap = max(3, int(w * 0.025))
    for x0, x1 in _runs(presence, int(w * 0.25), int(w * 0.75), 0.0):
        if x1 - x0 >= min_gap and x0 < g1 and x1 > g0:
            return False
    return True


def _strip_running_heads(page: pymupdf.Page, mask: Image.Image, running: frozenset) -> None:
    """Blank out running headers, footers and page numbers so they don't appear mid-page."""
    from .reflow import _PAGE_NO, _body_size, _norm

    bands = _bands(mask)
    if not bands:
        return
    H = mask.height
    body = _body_size(page.get_text("dict")["blocks"]) or 10
    for y0, y1 in {*bands[:2], *bands[-2:]}:
        if not (y1 < H * 0.1 or y0 > H * 0.9):
            continue
        clip = pymupdf.Rect(0, y0 / DETECT_ZOOM - 1, page.rect.width, y1 / DETECT_ZOOM + 1)
        lines = []
        for b in page.get_text("dict", clip=clip)["blocks"]:
            for l in b.get("lines", []):
                t = "".join(sp["text"] for sp in l["spans"]).strip()
                if t:
                    lines.append((t, max(sp["size"] for sp in l["spans"])))
        if lines and all(
            _PAGE_NO.match(t) or (_norm(t) in running and size < body * 1.15) for t, size in lines
        ):
            mask.paste(0, (0, y0, mask.width, y1))


def analyze_page(page: pymupdf.Page, opts: PdfOptions) -> tuple[list[Box], bool]:
    """Return content regions (in reading order) and whether the page is two-column."""
    if not opts.crop:
        r = page.rect
        return [(0, 0, r.width, r.height)], False

    img = _render_gray(page, DETECT_ZOOM)
    mask = imaging.ink_mask(img, opts.threshold).filter(ImageFilter.MedianFilter(3))
    _strip_running_heads(page, mask, opts.running)
    bbox = mask.getbbox()
    if not bbox:
        return [], False
    pad = int(min(img.size) * 0.01)
    bx0, by0 = max(0, bbox[0] - pad), max(0, bbox[1] - pad)
    bx1, by1 = min(img.width, bbox[2] + pad), min(img.height, bbox[3] + pad)
    content = mask.crop((bx0, by0, bx1, by1))

    def pts(x0, y0, x1, y1) -> Box:
        return (x0 / DETECT_ZOOM, y0 / DETECT_ZOOM, x1 / DETECT_ZOOM, y1 / DETECT_ZOOM)

    full = pts(bx0, by0, bx1, by1)
    if opts.mode == "fit" or opts.columns == "1":
        return [full], False

    gutter = _find_gutter(content)
    if gutter is None:
        if opts.columns != "2":
            return [full], False
        mid = content.width // 2
        gutter = (mid, mid + 1)

    g0, g1 = gutter
    gmid = (g0 + g1) // 2
    # Group consecutive bands: those crossing the gutter are full-width
    # (titles, wide figures); the rest form two-column blocks read left then right.
    groups: list[tuple[bool, int, int]] = []
    for y0, y1 in _bands(content):
        crosses = _band_crosses(content.crop((0, y0, content.width, y1)), g0, g1)
        if groups and groups[-1][0] == crosses:
            groups[-1] = (crosses, groups[-1][1], y1)
        else:
            groups.append((crosses, y0, y1))

    regions: list[Box] = []
    two_col = False
    for crosses, y0, y1 in groups:
        Y0, Y1 = by0 + y0, by0 + y1
        if crosses:
            regions.append(pts(bx0, Y0, bx1, Y1))
        else:
            two_col = True
            regions.append(pts(bx0, Y0, bx0 + gmid, Y1))
            regions.append(pts(bx0 + gmid, Y0, bx1, Y1))
    return regions, two_col


# --------------------------------------------------------------------------- rendering


def _render_regions(page: pymupdf.Page, regions: list[Box], scales: list[float], opts: PdfOptions) -> list[Image.Image]:
    zoom = max(scales)
    area = page.rect.width * page.rect.height * zoom * zoom
    if area > MAX_RENDER_PIXELS:
        zoom *= (MAX_RENDER_PIXELS / area) ** 0.5
    img = _render_gray(page, zoom)
    out = []
    for (x0, y0, x1, y1), s in zip(regions, scales):
        box = (round(x0 * zoom), round(y0 * zoom), round(x1 * zoom), round(y1 * zoom))
        part = img.crop(box)
        target = (max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s)))
        if part.size != target:
            part = part.resize(target, Image.LANCZOS)
        out.append(imaging.enhance(part, gamma=opts.gamma, bold=opts.bold, quantize=False))
    return out


class _Flow:
    """Stacks region images and cuts them into screen pages between text lines."""

    def __init__(self, w: int, h: int, threshold: int):
        self.w, self.h, self.threshold = w, h, threshold
        self.buf = Image.new("L", (w, 0), 255)
        self.pages: list[Image.Image] = []
        self.gap = max(4, w // 60)

    @property
    def current_page(self) -> int:
        """0-based index of the page that the next content will land on."""
        return len(self.pages) + (1 if self.buf.height >= self.h else 0)

    def add(self, img: Image.Image) -> None:
        gap = self.gap if self.buf.height else 0
        new = Image.new("L", (self.w, self.buf.height + gap + img.height), 255)
        new.paste(self.buf, (0, 0))
        new.paste(img, (0, self.buf.height + gap))
        self.buf = new
        while self.buf.height > self.h:
            cut = self._find_cut()
            self.pages.append(self.buf.crop((0, 0, self.w, cut)))
            rest = self.buf.crop((0, cut, self.w, self.buf.height))
            self.buf = self._trim_top(rest)

    def _find_cut(self) -> int:
        lo = int(self.h * 0.7)
        window = self.buf.crop((0, lo, self.w, self.h))
        rows = imaging.row_profile(imaging.ink_mask(window, self.threshold))
        for i in range(len(rows) - 1, -1, -1):
            if rows[i] == 0:
                return lo + i + 1
        return self.h  # no gap found (big picture): hard cut

    def _trim_top(self, img: Image.Image) -> Image.Image:
        bbox = imaging.ink_mask(img, self.threshold).getbbox()
        if not bbox:
            return Image.new("L", (self.w, 0), 255)
        return img.crop((0, bbox[1], self.w, img.height))

    def finish(self) -> list[Image.Image]:
        if self.buf.height:
            self.pages.append(self.buf)
            self.buf = Image.new("L", (self.w, 0), 255)
        return self.pages


def _pad(img: Image.Image, w: int, h: int, center: bool) -> Image.Image:
    canvas = Image.new("L", (w, h), 255)
    x = (w - img.width) // 2 if center else 0
    y = (h - img.height) // 2 if center else 0
    canvas.paste(img, (x, y))
    return canvas


def convert_pdf(src: str, dst: str, opts: PdfOptions, progress=None) -> PdfReport:
    W, H = opts.screen
    doc = pymupdf.open(src)
    if doc.needs_pass:
        raise SystemExit(f"{src} is password protected; remove the password first.")
    report = PdfReport()
    if not opts.running:
        from .reflow import _repeated_lines

        pages = [p.get_text("dict")["blocks"] for p in doc]
        opts.running = frozenset(_repeated_lines(pages, [p.rect.height for p in doc]))
    first = max(1, opts.first_page) - 1
    last = min(doc.page_count, opts.last_page or doc.page_count)
    flow = _Flow(W, H, opts.threshold)
    fit_pages: list[Image.Image] = []
    page_map: dict[int, int] = {}  # source page (1-based) -> output page (1-based)

    for pno in range(first, last):
        page = doc[pno]
        report.pages_in += 1
        regions, two_col = analyze_page(page, opts)
        report.two_column_pages += two_col
        if not regions:
            report.blank_pages += 1
            page_map[pno + 1] = (flow.current_page if opts.mode == "flow" else len(fit_pages)) + 1
            continue

        if opts.mode == "fit":
            x0, y0, x1, y1 = regions[0]
            s = min(W / (x1 - x0), H / (y1 - y0))
            img = _render_regions(page, regions, [s], opts)[0]
            page_map[pno + 1] = len(fit_pages) + 1
            fit_pages.append(_pad(img, W, H, center=True))
        else:
            widths = [r[2] - r[0] for r in regions]
            col_w = min(widths) if two_col else max(widths)
            base = W / col_w
            scales = [min(base, W / w) for w in widths]
            page_map[pno + 1] = flow.current_page + 1
            for img in _render_regions(page, regions, scales, opts):
                flow.add(img)
        if progress:
            progress(pno + 1 - first, last - first)

    pages = fit_pages if opts.mode == "fit" else [_pad(p, W, H, center=False) for p in flow.finish()]
    report.pages_out = len(pages)

    out = pymupdf.open()
    pt = 72 / 300  # pretend 300 dpi; the Kindle scales to fit anyway
    palette = Image.new("P", (1, 1))
    palette.putpalette([v for i in range(16) for v in (i * 17,) * 3])
    for img in pages:
        # 16 greys, stored as 4-bit PNG: what the panel shows, at half the size.
        img = img.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True, bits=4)
        p = out.new_page(width=W * pt, height=H * pt)
        p.insert_image(p.rect, stream=buf.getvalue())

    toc = []
    for level, title, page_no, *_ in doc.get_toc(simple=False):
        if page_no in page_map:
            toc.append([level, title, min(page_map[page_no], max(1, len(pages)))])
    if toc:
        try:
            out.set_toc(toc)
        except Exception:
            pass  # malformed outline levels in the source; book still works
    meta = {k: v for k, v in (doc.metadata or {}).items() if v and k in ("title", "author", "subject", "keywords")}
    if meta:
        out.set_metadata(meta)
    out.save(dst, garbage=3, deflate=True)
    return report
