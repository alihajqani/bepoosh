"""The customer's files: checked, cleaned and resized before anything leaves for the AI provider."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

Box = tuple[float, float, float, float]  # left, top, right, bottom as parts of the photo (0-1)
MAX_PIXELS = 50_000_000
MIN_SIDE = 256
MAX_SIDE = 1280
RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")  # shapes the image model can make


class BadImage(Exception):
    """The file is not a usable photo."""


def prepare(data: bytes) -> bytes:
    """Return an upright, resized JPEG without metadata (EXIF and GPS are dropped)."""
    try:
        image = Image.open(io.BytesIO(data))
        width, height = image.size
        if width * height > MAX_PIXELS or min(width, height) < MIN_SIDE:
            raise BadImage(f"size {width}x{height}")
        image.draft("RGB", (2 * MAX_SIDE, 2 * MAX_SIDE))  # a 48 MP JPEG took 420 MB of memory without this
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


def to_jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return out.getvalue()


def shape_of(ratio: str) -> float:
    width, height = ratio.split(":")
    return int(width) / int(height)


def distance(shape: float, wanted: float) -> float:
    return max(shape / wanted, wanted / shape) - 1


def nearest_ratio(photo: bytes) -> str:
    width, height = Image.open(io.BytesIO(photo)).size
    return min(RATIOS, key=lambda ratio: distance(width / height, shape_of(ratio)))
