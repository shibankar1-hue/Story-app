"""Image clean-up tuned for black-and-white e-ink screens.

E-ink panels show 16 shades of grey with weak contrast, so faint grey text,
colored text and thin fonts all look washed out. These helpers convert to
greyscale, stretch contrast, darken mid-tones, optionally thicken strokes and
snap to the 16 levels the panel can actually show.
"""

from __future__ import annotations

from PIL import Image, ImageFilter, ImageOps

_GAMMA_CACHE: dict[float, list[int]] = {}


def to_gray(img: Image.Image) -> Image.Image:
    """Greyscale, with transparency flattened onto white.

    A transparent PNG converted naively turns its see-through pixels black,
    which is why some diagrams show up as solid black boxes on a Kindle.
    """
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    return img.convert("L")


def darken(img: Image.Image, gamma: float) -> Image.Image:
    """Gamma > 1 darkens mid greys (thin/grey text) while keeping white paper white."""
    if gamma == 1.0:
        return img
    lut = _GAMMA_CACHE.get(gamma)
    if lut is None:
        lut = [round(255 * ((i / 255) ** gamma)) for i in range(256)]
        _GAMMA_CACHE[gamma] = lut
    return img.point(lut)


def quantize16(img: Image.Image) -> Image.Image:
    """Snap to the 16 grey levels of a Kindle panel (also makes PNGs smaller)."""
    return img.point([min(255, round(i / 17) * 17) for i in range(256)])


def fit_within(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    """Shrink (never enlarge) to fit the screen."""
    if img.width <= max_w and img.height <= max_h:
        return img
    img = img.copy()
    img.thumbnail((max_w, max_h), Image.LANCZOS)
    return img


def enhance(
    img: Image.Image,
    gamma: float = 1.4,
    sharpen: bool = True,
    bold: bool = False,
    autocontrast: bool = True,
    quantize: bool = True,
) -> Image.Image:
    img = to_gray(img)
    if autocontrast:
        img = ImageOps.autocontrast(img, cutoff=(0.5, 0.5), preserve_tone=True)
    img = darken(img, gamma)
    if bold:
        # MinFilter grows dark strokes by one pixel: like KOReader's "embolden".
        img = img.filter(ImageFilter.MinFilter(3))
    if sharpen:
        img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=80, threshold=2))
    if quantize:
        img = quantize16(img)
    return img


def ink_mask(img: Image.Image, threshold: int = 200) -> Image.Image:
    """255 where there is ink (pixel darker than threshold), 0 for paper."""
    return img.point(lambda p: 255 if p < threshold else 0)


def column_profile(mask: Image.Image) -> list[float]:
    """Fraction of inked pixels in each column (0..1)."""
    return [v / 255 for v in mask.resize((mask.width, 1), Image.BOX).tobytes()]


def row_profile(mask: Image.Image) -> list[float]:
    """Fraction of inked pixels in each row (0..1)."""
    return [v / 255 for v in mask.resize((1, mask.height), Image.BOX).tobytes()]
