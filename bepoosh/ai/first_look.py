"""The first look at a photo, before the expensive picture: is it something we may use, and will it come out well?

Blurred, dark and tiny photos are found here for free. The rest is one cheap question to the vision model.
"""
from __future__ import annotations

import io
from dataclasses import replace

from PIL import Image, ImageFilter, ImageStat

from .photos import Box
from .provider import Provider
from .replies import Check

# Measured on 2026-12-25 on 58 real photos: sharpness 231 and more, 182 with the item tiny on a white page. The same
# photos clearly blurred: 21 and less. Light: 152 and more on the good ones, 22-38 at a seventh of their light.
# Set far below the good ones on purpose: a false alarm costs a customer more than a photo that slips through.
MIN_LONG_SIDE = 500  # pixels
MIN_SHARPNESS = 20
MIN_LIGHT = 50  # of 255
MIN_PERSON = 300  # pixels, the longest side of the person in the photo we send
LAPLACE = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), 1, 128)  # shows edges only
TILES = 6


def light(grey: Image.Image) -> int:
    """How bright the brightest tenth of the photo is. An average would call black clothes a dark photo."""
    left = grey.width * grey.height / 10
    histogram = grey.histogram()
    for value in range(255, 0, -1):
        left -= histogram[value]
        if left <= 0:
            return value
    return 0


def sharpness(grey: Image.Image) -> float:
    """Of the sharpest of 36 tiles: a soft background is fine, and so is a ring in the middle of a white page."""
    edges = grey.filter(LAPLACE)
    width, height = grey.size
    return max(ImageStat.Stat(edges.crop((x * width // TILES + 1, y * height // TILES + 1,
                                          (x + 1) * width // TILES - 1, (y + 1) * height // TILES - 1))).var[0]
               for x in range(TILES) for y in range(TILES))


def weak_spot(photo: bytes) -> str:
    """"small", "dark", "blurry" or "" for a photo from `photos.prepare`. Costs nothing."""
    image = Image.open(io.BytesIO(photo))
    if max(image.size) < MIN_LONG_SIDE:
        return "small"
    grey = image.convert("L")
    grey.thumbnail((640, 640))
    if light(grey) < MIN_LIGHT:
        return "dark"
    return "blurry" if sharpness(grey) < MIN_SHARPNESS else ""


def is_far(photo: bytes, box: Box | None) -> bool:
    if not box:
        return False
    width, height = Image.open(io.BytesIO(photo)).size
    return max((box[2] - box[0]) * width, (box[3] - box[1]) * height) < MIN_PERSON


def look_at_person(ai: Provider, photo: bytes, accept: bool = False) -> Check:
    """`accept`: the customer has heard our advice and goes on. That skips advice, never what we may not do."""
    weak = "" if accept else weak_spot(photo)
    if weak:
        return Check(advice=weak)
    check = ai.check_person(photo)
    if not check.advice and is_far(photo, check.box):
        check = replace(check, advice="far")
    return replace(check, advice="", warned=True) if accept else check


def look_at_item(ai: Provider, photo: bytes, accept: bool = False, want: str = "") -> Check:
    """`want`: the piece of an outfit that the customer chose."""
    weak = "" if accept else weak_spot(photo)
    if weak:
        return Check(advice=weak)
    check = ai.check_item(photo, want)
    if want:
        check = replace(check, want=want, pieces=False, covers="upper" if want == "top" else "legs")
    return replace(check, advice="", warned=True) if accept else check


def too_short(person: Check, item: Check) -> bool:
    """The item is worn where the photo of the person has ended. Unknown counts as fine."""
    needs = {"legs": ("waist", "hips"), "feet": ("waist", "hips", "thighs", "knees")}
    return person.low in needs.get(item.covers, ())
