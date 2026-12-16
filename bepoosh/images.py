"""Image clean-up before anything leaves for the AI provider."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

MAX_PIXELS = 50_000_000
MIN_SIDE = 256
MAX_SIDE = 1280


class BadImage(Exception):
    """The file is not a usable photo."""


def prepare(data: bytes) -> bytes:
    """Return an upright, resized JPEG without metadata (EXIF and GPS are dropped)."""
    try:
        image = Image.open(io.BytesIO(data))
        width, height = image.size
        if width * height > MAX_PIXELS or min(width, height) < MIN_SIDE:
            raise BadImage(f"size {width}x{height}")
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            white = Image.new("RGBA", image.size, "white")
            image = Image.alpha_composite(white, image)
        image = image.convert("RGB")
    except BadImage:
        raise
    except Exception as error:  # Pillow raises many types on broken files
        raise BadImage(type(error).__name__) from error
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    image.info.clear()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()

