"""Image clean-up before anything leaves for the AI provider, and a free check of what comes back."""
from __future__ import annotations

import io
import logging

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

log = logging.getLogger("bepoosh")

MAX_PIXELS = 50_000_000
MIN_SIDE = 256
MAX_SIDE = 1280
MAX_RESULT = 2560  # longest side of the finished photo
RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")  # shapes the image model can make
GRID = 256  # the two photos are compared at this size
MAX_WIDER = 1.1  # good results changed up to 1.07 x the body's width, bad ones 1.13 x or more (2026-12-24)
ITEM_SIDE = 2560  # longest side of the item's frame: large, or a small item loses its collar and buttons
MIN_ITEM = 0.25  # an item narrower than this part of the frame would lose its details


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






def _jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return out.getvalue()


def _around(size: tuple[int, int], body: tuple[float, float, float, float]) -> tuple[int, int, int, int] | None:
    """The smallest box around the body, with room for the clothes, in a shape the model can make."""
    width, height = size
    left, top, right, bottom = body[0] * width, body[1] * height, body[2] * width, body[3] * height
    side, above = (right - left) * 0.2, (bottom - top) * 0.04
    left, top, right, bottom = left - side, max(0, top - above), right + side, min(height, bottom + above)
    boxes = []
    for shape in map(_shape, RATIOS):
        tall = max(bottom - top, (right - left) / shape)
        wide = tall * shape
        if wide <= width and tall <= height:
            x = min(max((left + right - wide) / 2, 0), width - wide)
            y = min(max((top + bottom - tall) / 2, 0), height - tall)
            boxes.append((wide * tall, (round(x), round(y), round(x + wide), round(y + tall))))
    area, box = min(boxes, default=(width * height, None))
    return box if area < 0.8 * width * height else None


class View:
    """The part of the customer's photo the model works on: the person, large, without the scenery.

    The larger the person, the better the model sees the item, and what is outside the view cannot change.
    `box` is None when the whole photo is used: the body is unknown, or it fills the photo already.
    """

    def __init__(self, photo: bytes, body: tuple[float, float, float, float] | None):
        self._whole, self.photo, self.box = photo, photo, None
        self.body_width = body[2] - body[0] if body else None
        if not body:
            return
        image = Image.open(io.BytesIO(photo))
        self.box = _around(image.size, body)
        log.info("body at %s of %sx%s, view %s", [round(v, 2) for v in body], *image.size, self.box)
        if self.box:
            part = image.crop(self.box)
            self.body_width *= image.width / part.width
            scale = MAX_SIDE / max(part.size)
            self.photo = _jpeg(part.resize((round(part.width * scale), round(part.height * scale)), Image.LANCZOS))

    def put_back(self, picture: bytes) -> bytes:
        """The whole photo with the finished picture in its place, behind a soft edge."""
        if not self.box:
            return picture
        try:
            whole, new = Image.open(io.BytesIO(self._whole)), Image.open(io.BytesIO(picture)).convert("RGB")
            width, height = whole.size
            # enlarge the photo to the detail of the new picture: shrinking the picture would blur the fabric
            scale = max(MAX_SIDE / max(whole.size), new.width / (self.box[2] - self.box[0]))
            scale = min(scale, MAX_RESULT / max(whole.size))
            left, top, right, bottom = (round(v * scale) for v in self.box)
            size, soft = (right - left, bottom - top), round(12 * scale)
            # no soft edge where the view ends at the photo's own border: there is nothing to blend with
            solid = (soft if self.box[0] > 0 else -soft, soft if self.box[1] > 0 else -soft,
                     size[0] - soft if self.box[2] < width else size[0] + soft,
                     size[1] - soft if self.box[3] < height else size[1] + soft)
            mask = Image.new("L", (size[0] + 2 * soft, size[1] + 2 * soft), 0)
            ImageDraw.Draw(mask).rectangle([v + soft for v in solid], fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(soft / 3)).crop((soft, soft, size[0] + soft, size[1] + soft))
            whole = whole.resize((round(width * scale), round(height * scale)), Image.LANCZOS)
            whole.paste(new.resize(size, Image.LANCZOS), (left, top), mask)
            return _jpeg(whole)
        except Exception as error:  # Pillow raises many types on broken files
            raise BadImage(type(error).__name__) from error



def trim(picture: Image.Image) -> Image.Image:
    """The item without the plain border of a shop photo. A photo with anything else at its edges is kept whole."""
    picture = picture.convert("RGB")
    paper = Image.new("RGB", picture.size, picture.getpixel((2, 2)))
    differs = ImageChops.difference(picture, paper).convert("L").point(lambda v: 255 if v > 18 else 0)
    box = differs.filter(ImageFilter.MedianFilter(5)).getbbox()  # the filter drops dust and JPEG noise
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < 0.02 * picture.width * picture.height:
        return picture
    edge = max(picture.size) // 100
    return picture.crop((max(0, box[0] - edge), max(0, box[1] - edge),
                         min(picture.width, box[2] + edge), min(picture.height, box[3] + edge)))


def fit_item(item: bytes, person: bytes, body_width: float,
             place: tuple[float, float, float, float] | None = None) -> bytes:
    """The item's photo on a white frame shaped like the person's photo, as wide as the person's body.

    Shop photos fill their frame. Given one as it is, the model enlarges the body to meet the item halfway.
    `place` is where the item is in its photo (0-1); without it only a plain border can be cut away.
    """
    picture, (width, height) = Image.open(io.BytesIO(item)), Image.open(io.BytesIO(person)).size
    if place:
        left, top, right, bottom = place
        picture = picture.crop((round(max(0, left - 0.02) * picture.width), round(max(0, top - 0.02) * picture.height),
                                round(min(1, right + 0.02) * picture.width),
                                round(min(1, bottom + 0.02) * picture.height)))
    else:
        picture = trim(picture)
    scale = ITEM_SIDE / max(width, height)
    frame = Image.new("RGB", (round(width * scale), round(height * scale)), "white")
    scale = min(max(body_width, MIN_ITEM) * frame.width / picture.width, frame.height / picture.height)
    picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.LANCZOS)
    frame.paste(picture, ((frame.width - picture.width) // 2, (frame.height - picture.height) // 2))
    return _jpeg(frame)


def _shape(ratio: str) -> float:
    width, height = ratio.split(":")
    return int(width) / int(height)


def _off(shape: float, wanted: float) -> float:
    return max(shape / wanted, wanted / shape) - 1


def nearest_ratio(photo: bytes) -> str:
    width, height = Image.open(io.BytesIO(photo)).size
    return min(RATIOS, key=lambda ratio: _off(width / height, _shape(ratio)))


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
        wanted, shape = _shape(nearest_ratio(before)), old.width / old.height
        if _off(new.width / new.height, wanted) > 0.05:
            return [f"framing {new.width}x{new.height}"]
        if not body_width or _off(shape, wanted) > 0.03:  # nothing to compare with, or the photos do not line up
            return []
        changed = changed_width(old, new)
    except Exception as error:  # Pillow raises many types on broken files
        log.warning("try-on picture could not be compared: %s", type(error).__name__)
        return []
    log.info("try-on changed %.0f%% of the width, the body was %.0f%%", changed * 100, body_width * 100)
    return [f"body {body_width:.0%} -> {changed:.0%}"] if changed > body_width * MAX_WIDER else []
