"""Is it still the same person? The free part of the answer, and which faults may never be sent."""
from __future__ import annotations

import io
import logging

from PIL import Image, ImageChops, ImageFilter

from .photos import distance, nearest_ratio, shape_of

log = logging.getLogger("bepoosh")
FLAWS = ("body", "pose", "objects", "face", "framing", "skin", "item")
SERIOUS = {"body", "face", "framing", "skin"}  # not sent; the others are worth one more try, not a refund
NEVER = {"framing", "skin"}  # not sent even to a customer who was warned: a broken picture, or bare skin
GRID = 256  # the two photos are compared at this size
MAX_WIDER = 1.1  # good results changed up to 1.07 x the body's width, bad ones 1.13 x or more (2026-12-24)


def serious(found: list[str], kinds: set[str] = SERIOUS) -> bool:
    return any(fault.split()[0] in kinds for fault in found)  # "body 29% -> 40%" is a body fault


def changed_width(before: Image.Image, after: Image.Image) -> float:
    """How much of the frame's width differs between two aligned photos (0-1), in its widest band of rows."""
    small = [i.convert("RGB").resize((GRID, GRID)).filter(ImageFilter.GaussianBlur(2)) for i in (before, after)]
    red, green, blue = ImageChops.difference(*small).split()
    differs = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda v: 255 if v > 30 else 0)
    pixels, widths = differs.filter(ImageFilter.MedianFilter(5)).load(), []
    for y in range(GRID):
        longest, start, last = 0, 0, -GRID
        for x in range(GRID):
            if pixels[x, y]:
                if x - last > 8:  # a real gap; smaller ones are parts that happen to have the old colour
                    start = x
                last = x
                longest = max(longest, x - start + 1)
        widths.append(longest)
    return sorted(widths, reverse=True)[GRID // 20] / GRID  # skip the top rows, which may be noise


def flaws(before: bytes, after: bytes, body_width: float | None) -> list[str]:
    """Faults that need no AI: another frame shape, or a body that grew past its old outline."""
    try:
        old, new = Image.open(io.BytesIO(before)), Image.open(io.BytesIO(after))
        wanted, shape = shape_of(nearest_ratio(before)), old.width / old.height
        if distance(new.width / new.height, wanted) > 0.05:
            return [f"framing {new.width}x{new.height}"]
        if not body_width or distance(shape, wanted) > 0.03:  # nothing to compare with, or the photos do not line up
            return []
        changed = changed_width(old, new)
    except Exception as error:  # Pillow raises many types on broken files
        log.warning("try-on picture could not be compared: %s", type(error).__name__)
        return []
    log.info("try-on changed %.0f%% of the width, the body was %.0f%%", changed * 100, body_width * 100)
    return [f"body {body_width:.0%} -> {changed:.0%}"] if changed > body_width * MAX_WIDER else []
