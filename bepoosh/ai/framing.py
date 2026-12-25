"""How the customer and the item are shown to the image model, and how its picture goes back into the photo."""
from __future__ import annotations

import io
import logging

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .photos import MAX_SIDE, RATIOS, BadImage, Box, shape_of, to_jpeg

log = logging.getLogger("bepoosh")
MAX_RESULT = 2560  # longest side of the finished photo
ITEM_SIDE = 2560  # longest side of the item's frame: large, or a small item loses its collar and buttons
ITEM_SHAPES = (1, 3 / 4)  # width : height of that frame
MIN_ITEM = 0.25  # an item narrower than this part of the frame would lose its details


def _around(size: tuple[int, int], body: Box) -> tuple[int, int, int, int] | None:
    """The smallest box around the body, with room for the clothes, in a shape the model can make."""
    width, height = size
    left, top, right, bottom = body[0] * width, body[1] * height, body[2] * width, body[3] * height
    side, above = (right - left) * 0.2, (bottom - top) * 0.04
    left, top, right, bottom = left - side, max(0, top - above), right + side, min(height, bottom + above)
    boxes = []
    for shape in map(shape_of, RATIOS):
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

    def __init__(self, photo: bytes, body: Box | None):
        self._whole, self.photo, self.box = photo, photo, None
        self.body = body  # inside `photo`
        if not body:
            return
        image = Image.open(io.BytesIO(photo))
        self.box = _around(image.size, body)
        log.info("body at %s of %sx%s, view %s", [round(v, 2) for v in body], *image.size, self.box)
        if self.box:
            part = image.crop(self.box)
            left, top = self.box[:2]
            self.body = tuple((v * full - start) / size for v, full, start, size in zip(
                body, image.size * 2, (left, top) * 2, part.size * 2))
            scale = MAX_SIDE / max(part.size)
            self.photo = to_jpeg(part.resize((round(part.width * scale), round(part.height * scale)), Image.LANCZOS))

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
            return to_jpeg(whole)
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


def hide_face(item: bytes, face: Box | None) -> bytes:
    """The item's photo without the face of the person who wears it: it once ended up on the customer."""
    if not face:
        return item
    picture = Image.open(io.BytesIO(item)).convert("RGB")
    left, top, right, bottom = (v * side for v, side in zip(face, picture.size * 2))
    ImageDraw.Draw(picture).ellipse((left, top, right, bottom), fill="white")
    return to_jpeg(picture)


def fit_item(item: bytes, person: bytes, body_width: float, place: Box | None = None) -> bytes:
    """The item's photo on a white frame, as wide in it as the body is in the person's photo.

    Shop photos fill their frame. Given one as it is, the model enlarges the body to meet the item halfway.
    The frame must have another shape than the person's: over one of the same shape, the model may just lay the item.
    `place` is where the item is in its photo (0-1); without it only a plain border can be cut away.
    """
    picture, (width, height) = Image.open(io.BytesIO(item)), Image.open(io.BytesIO(person)).size
    shape = max(ITEM_SHAPES, key=lambda s: abs(s - width / height))
    if place:
        left, top, right, bottom = place
        picture = picture.crop((round(max(0, left - 0.02) * picture.width), round(max(0, top - 0.02) * picture.height),
                                round(min(1, right + 0.02) * picture.width),
                                round(min(1, bottom + 0.02) * picture.height)))
    else:
        picture = trim(picture)
    frame = Image.new("RGB", (round(ITEM_SIDE * shape), ITEM_SIDE), "white")
    scale = min(max(body_width, MIN_ITEM) * frame.width / picture.width, frame.height / picture.height)
    picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.LANCZOS)
    frame.paste(picture, ((frame.width - picture.width) // 2, (frame.height - picture.height) // 2))
    return to_jpeg(frame)
