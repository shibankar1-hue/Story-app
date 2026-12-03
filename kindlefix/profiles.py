"""Screen sizes of common Kindle models (portrait, in pixels)."""

DEVICES = {
    # name: (width, height, description)
    "basic": (1072, 1448, "Kindle (2022/2024), 6\" 300 ppi"),
    "basic-old": (600, 800, "Kindle (10th gen and older), 6\" 167 ppi"),
    "paperwhite": (1264, 1680, "Kindle Paperwhite 12th gen (2024), 7\" 300 ppi"),
    "paperwhite-11": (1236, 1648, "Kindle Paperwhite 11th gen (2021), 6.8\" 300 ppi"),
    "paperwhite-old": (1072, 1448, "Kindle Paperwhite 7th-10th gen, 6\" 300 ppi"),
    "oasis": (1264, 1680, "Kindle Oasis, 7\" 300 ppi"),
    "scribe": (1860, 2480, "Kindle Scribe, 10.2\" 300 ppi"),
}

DEFAULT_DEVICE = "paperwhite"

# Short names for the app's device picker: (name, subtitle, screen inches)
LABELS = {
    "basic": ("Kindle", "2022 & later", 6.0),
    "basic-old": ("Kindle", "2019 & earlier", 6.0),
    "paperwhite": ("Paperwhite", "2024", 7.0),
    "paperwhite-11": ("Paperwhite", "2021", 6.8),
    "paperwhite-old": ("Paperwhite", "2015\u20132018", 6.0),
    "oasis": ("Oasis", "7-inch", 7.0),
    "scribe": ("Scribe", "10.2-inch", 10.2),
}


def screen_size(device: str, landscape: bool = False) -> tuple[int, int]:
    try:
        w, h, _ = DEVICES[device]
    except KeyError:
        raise SystemExit(
            f"Unknown device '{device}'. Choose one of: {', '.join(DEVICES)}"
        )
    return (h, w) if landscape else (w, h)
