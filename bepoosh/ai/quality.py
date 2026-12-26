"""Is it still the same person? The free part of the answer, and which faults may never be sent."""
from __future__ import annotations

import io
import logging
import re
from itertools import islice

from PIL import Image, ImageChops, ImageFilter

from .photos import Box, distance, nearest_ratio, shape_of

log = logging.getLogger("bepoosh")
FLAWS = ("body", "parts", "pose", "objects", "face", "framing", "skin", "tone", "item")
SERIOUS = {"body", "face", "framing", "skin", "parts"}  # not sent; the others are worth one more try, not a refund
NEVER = {"framing", "skin", "parts"}  # not sent even to a customer who was warned: a broken picture, or bare skin
MAX_LOST = 0.6  # 78 pairs of good pictures: 0.36 at most; the real one without legs: 0.85 (2026-12-25)
SHARE = 58  # of 576: a colour on a tenth of the item is one of its colours, less is a detail or a shadow
GRID = 256  # the two photos are compared at this size
MAX_WIDER = 1.1  # good results changed up to 1.07 x the body's width, bad ones 1.13 x or more (2026-12-24)


def serious(found: list[str], kinds: set[str] = SERIOUS) -> bool:
    return any(fault.split()[0] in kinds for fault in found)  # "body 29% -> 40%" is a body fault


HARMLESS = set("arm arms forearm forearms upper lower elbow elbows wrist wrists hand hands neck and both "
               "the left right calf calves ankle ankles foot feet".split())


def judged(answer: dict) -> list[str]:
    """The faults in the vision model's answer. What it saw counts more than its verdict:

    it calls a closed shirt that is worn open "same", and the bare arms of a T-shirt "changed" skin.
    """
    found = [name for name in FLAWS if answer.get(name) == "changed"]
    bare = set(re.findall(r"[a-z]+", str(answer.get("bare2")).lower()))
    if "skin" in found and bare and bare <= HARMLESS:
        found.remove("skin")
    worn, shop = ({"open", "closed"} & set(re.findall(r"[a-z]+", str(answer.get(key)).lower()))
                  for key in ("front2", "front3"))
    if len(worn) == len(shop) == 1 and worn != shop and "item" not in found:
        found.append("item")
    return found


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


def lost_end(before: Image.Image, after: Image.Image, body: Box, item: Image.Image | None = None) -> float:
    """How much of the lowest part of the body now looks like the scenery beside it (0-1).

    Only the lower end is measured: higher up, a coat that makes way for a shirt uncovers scenery too. What has a
    colour of the item is not counted as lost, or a green dress on grass would be.
    """
    size = 128
    left, top, right, bottom = (round(v * size) for v in body)
    beside = [x for x in range(size) if left - 14 <= x < left - 2 or right + 2 <= x < right + 14]
    if not beside:  # the body fills the photo: there is nothing to compare with
        return 0.0
    old, new = (i.convert("RGB").resize((size, size)).filter(ImageFilter.GaussianBlur(1.5)).load()
                for i in (before, after))
    worn = []
    if item:  # its middle: the rest of a shop photo may be wall or paper
        width, height = item.size
        middle = item.convert("RGB").crop((width // 4, height // 4, width - width // 4, height - height // 4))
        worn = [colour for count, colour in middle.resize((24, 24)).getcolors(24 * 24) for _ in range(count)]

    def like(colour, others, least: int = 1) -> bool:
        same = (1 for other in others if max(abs(a - b) for a, b in zip(colour, other)) < 20)
        return sum(islice(same, least)) == least

    was = lost = 0
    for y in range(bottom - max(3, round((bottom - top) * 0.04)), bottom):
        scenery = [old[x, y] for x in beside]  # of the old photo: in the new one a wider body may stand there
        for x in range(left, right):
            if not like(old[x, y], scenery):
                was += 1
                lost += like(new[x, y], scenery) and not like(new[x, y], worn, SHARE)
    return lost / was if was else 0.0


def flaws(before: bytes, after: bytes, body: Box | None, item: bytes | None = None) -> list[str]:
    """Faults that need no AI: another frame shape, lost legs, or a body that grew past its old outline."""
    try:
        old, new = Image.open(io.BytesIO(before)), Image.open(io.BytesIO(after))
        wanted, shape, made = shape_of(nearest_ratio(before)), old.width / old.height, new.width / new.height
        lined_up = distance(made, shape) <= 0.03
        if not lined_up and distance(made, wanted) > 0.05:  # the model may keep the photo's shape, not ours
            return [f"framing {new.width}x{new.height}"]
        if not body or not lined_up:  # nothing to compare with
            return []
        lost = lost_end(old, new, body, Image.open(io.BytesIO(item)) if item else None)
        changed, width = changed_width(old, new), body[2] - body[0]
    except Exception as error:  # Pillow raises many types on broken files
        log.warning("try-on picture could not be compared: %s", type(error).__name__)
        return []
    log.info("try-on changed %.0f%% of the width, the body was %.0f%%; %.0f%% of its lower end is gone",
             changed * 100, width * 100, lost * 100)
    found = [f"parts {lost:.0%} lost"] if lost > MAX_LOST else []
    return found + ([f"body {width:.0%} -> {changed:.0%}"] if changed > width * MAX_WIDER else [])
