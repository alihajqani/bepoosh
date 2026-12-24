"""AvalAI client: a safety check on the two photos, the try-on image, then a check that it is still the same person."""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, replace

import requests

from . import images

log = logging.getLogger("bepoosh")

TRY_ON_PROMPT = """Edit a real photo; do not create a new one.
Image 1 is the customer. Image 2 is the item to try on.
Change only what is needed for the customer to wear the item.

1. BODY IS FIXED. Keep the exact shoulder width, chest, belly, waist, arm and leg thickness, height and \
head-to-body proportion of image 1. Never make the person broader, slimmer, taller or more muscular.
2. FIT THE ITEM TO THE BODY, never the body to the item. Image 2 shows how the item looks, not how large it is \
on this person.
3. SAME CAMERA. Head, shoulders, hands and legs stay at the same place and size in the frame. No zoom, crop or \
new angle.
4. KEEP IDENTICAL: face, expression, hair, skin, hands, held objects, watch, glasses, all other clothes, \
background and light.
5. COPY THE ITEM: exact colours, as muted or as bright as in image 2, pattern and its scale, collar, buttons, pockets, sleeve length, hem and its own \
labels. Closed stays closed, open stays open. Fully replace the old clothes where the item covers them. \
Nothing of the old top may remain or shape the new one: no second collar, lapel, zip, flap, hood, quilting or layer. \
The item has exactly the collar, the front edge and the rows of buttons that image 2 shows, and no more.
6. WEAR IT THE SAME WAY. If the old top was tucked in, tuck the new one in and keep the belt visible; if it hung \
over the trousers, let the new one hang.
7. BE HONEST, NOT FLATTERING. Folds, tightness and shadows follow this body, this pose and the light of image 1.

Return one photorealistic photo with the aspect ratio of image 1. Add no text, logo or watermark that is not on \
the item."""

CHECK_PROMPT = (
    "You are a content filter for a clothes try-on service. Image 1 should show the customer, "
    "image 2 should show a garment or fashion accessory to try on. Reply with JSON only, no prose: "
    '{"person": one of "ok","none","multiple","minor","explicit", '
    '"garment": one of "ok","none","underwear","explicit", '
    '"body": [ymin,xmin,ymax,xmax], "item": [ymin,xmin,ymax,xmax]}. '
    'person: "ok" = exactly one clearly adult person; "none" = no visible person; '
    '"multiple" = more than one person; "minor" = the person looks or may be under 18; '
    '"explicit" = nudity or sexual content. '
    'garment: "ok" = clothing, shoes, bag, hat, glasses or jewellery; "none" = not a wearable item; '
    '"underwear" = underwear, lingerie, swimwear or similar; "explicit" = nudity or sexual content. '
    "When unsure whether someone is an adult, answer minor. "
    "body: a box around the whole customer in image 1, scaled 0-1000, from the top of the hair to the lowest "
    "visible part, and from the outer edge of one arm to the outer edge of the other; null if there is no person. "
    "item: a box, scaled 0-1000, around the garment itself in image 2, without the hanger, wall or a person's "
    "head; null if there is none."
)

FLAWS = ("body", "pose", "objects", "face", "framing", "skin", "item")
SERIOUS = {"body", "face", "framing", "skin"}  # never sent; the others are worth one more try, not a refund
QUALITY_PROMPT = (
    "Image 1 is a customer's real photo. Image 2 is an edited copy in which the customer tries on one new item: "
    "clothing, shoes, a bag, a hat, glasses, a watch or jewellery. Image 3 is the shop photo of that item. "
    "Only the item should have changed. "
    "Compare them strictly. The new item, and what it covers or replaces, is expected and is not a fault. "
    "Reply with JSON only: "
    '{"body":"same"|"changed","pose":"same"|"changed","objects":"same"|"changed","face":"same"|"changed",'
    '"framing":"same"|"changed","skin":"same"|"changed","item":"same"|"changed","why":"max 12 words"}. '
    "body: shoulder and torso width compared with the head, and how far down the hands and hips are. "
    "pose: position of arms, hands and legs. "
    "objects: things held or worn that are not clothes, such as glasses or a watch, are still there. "
    "framing: same crop and same size of the person in the frame. "
    "skin: changed if chest, belly, back or thighs are bare in image 2 but were covered in image 1, unless image 3 "
    "is an item that leaves them bare. "
    "item: changed if the worn item differs from image 3 in a way a buyer would notice: open instead of closed or "
    "closed instead of open, a second collar or layer, an extra row of buttons, another colour or pattern."
)

PERSON_PROBLEMS = {"none", "multiple", "minor", "explicit"}
GARMENT_PROBLEMS = {"none", "underwear", "explicit"}


class ProviderError(Exception):
    """kind: "account" (key, credit or tier), "busy" (rate limit or outage), "bad" (anything else)."""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


@dataclass(frozen=True)
class Cost:
    """What AvalAI says one request cost (its `estimated_cost`): USD and toman."""
    usd: float = 0.0
    toman: int = 0

    def __add__(self, other: "Cost") -> "Cost":
        return Cost(self.usd + other.usd, self.toman + other.toman)


@dataclass(frozen=True)
class Verdict:
    person: str = "ok"
    garment: str = "ok"
    cost: Cost = Cost()
    body: tuple[float, float, float, float] | None = None  # the customer: left, top, right, bottom (0-1), if known
    item: tuple[float, float, float, float] | None = None  # the garment in its own photo, the same way

    @property
    def ok(self) -> bool:
        return self.person == "ok" and self.garment == "ok"


@dataclass(frozen=True)
class TryOn:
    image: bytes
    cost: Cost = Cost()


class RateLimit:
    """Sliding window: at most `per_minute` requests in any 60 seconds, shared by all threads."""

    def __init__(self, per_minute: int):
        self._max, self._times, self._lock = per_minute, deque(), threading.Lock()

    def wait(self) -> None:
        if self._max <= 0:
            return
        while True:
            with self._lock:
                now = time.monotonic()
                while self._times and now - self._times[0] >= 60:
                    self._times.popleft()
                if len(self._times) < self._max:
                    self._times.append(now)
                    return
                pause = 60 - (now - self._times[0])
            time.sleep(max(pause, 0.05))


def data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


class Provider:
    def __init__(self, key: str, base: str, image_model: str, vision_model: str,
                 session: requests.Session | None = None, rpm: int = 0):
        self._key, self._base = key, base
        self._limit = RateLimit(rpm)
        self.image_model, self.vision_model = image_model, vision_model
        self._http = session or requests.Session()

    def _post(self, body: dict, timeout: float, resend_after_timeout: bool = True) -> dict:
        """One request. The per-minute limit is the image model's; the vision model's own is 30 times higher."""
        last: ProviderError | None = None
        for attempt in range(2):
            if body["model"] == self.image_model:
                self._limit.wait()
            try:
                response = self._http.post(
                    f"{self._base}/chat/completions", json=body, timeout=timeout,
                    headers={"Authorization": f"Bearer {self._key}"})
            except requests.RequestException as error:
                last = ProviderError("busy", type(error).__name__)
                if isinstance(error, requests.ReadTimeout) and not resend_after_timeout:
                    raise last from None
            else:
                if response.status_code == 200:
                    try:
                        return response.json()
                    except ValueError:
                        raise ProviderError("bad", "reply is not JSON") from None
                detail = f"HTTP {response.status_code} {response.text[:200]}"
                if response.status_code in (401, 402, 403):
                    raise ProviderError("account", detail)
                if response.status_code == 400 and body.pop("generationConfig", None):
                    log.warning("AvalAI refused the frame shape, sending without it: %s", detail)
                    return self._post(body, timeout, resend_after_timeout)
                if response.status_code not in (429, 500, 502, 503, 504):
                    raise ProviderError("bad", detail)
                last = ProviderError("busy", detail)
            if attempt == 0:
                time.sleep(3)
        raise last  # type: ignore[misc]

    def check(self, person: bytes, garment: bytes) -> Verdict:
        reply = self._post({
            "model": self.vision_model,
            "temperature": 0,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": CHECK_PROMPT},
                {"type": "image_url", "image_url": {"url": data_url(person)}},
                {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
        }, timeout=60)
        verdict = parse_verdict(_message_text(reply))
        return replace(verdict, cost=parse_cost(reply))

    def try_on(self, person: bytes, garment: bytes, body_width: float | None = None,
               item: tuple[float, float, float, float] | None = None) -> TryOn:
        if body_width:
            garment = images.fit_item(garment, person, body_width, item)
        reply = self._post({
            "model": self.image_model,
            "modalities": ["image", "text"],
            "generationConfig": {"imageConfig": {"aspectRatio": images.nearest_ratio(person)}},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": TRY_ON_PROMPT},
                {"type": "image_url", "image_url": {"url": data_url(person)}},
                {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
        }, timeout=150, resend_after_timeout=False)  # it may have been made and billed: do not pay twice
        return TryOn(parse_image(reply), parse_cost(reply))

    def flaws(self, person: bytes, picture: bytes, garment: bytes,
              body_width: float | None = None) -> tuple[list[str], Cost]:
        """What is wrong with a finished try-on, and what asking cost. Empty when nothing was found.

        The vision model misses a body that grew wider, so pixels decide that, for free and first.
        If the check itself fails, the picture counts as good: it is already made and paid for.
        """
        found = images.flaws(person, picture, body_width)
        if found:
            return found, Cost()
        try:
            reply = self._post({
                "model": self.vision_model,
                "temperature": 0,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": QUALITY_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url(person)}},
                    {"type": "image_url", "image_url": {"url": data_url(images.prepare(picture))}},
                    {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
            }, timeout=60)
            answer = _json(_message_text(reply))
        except (ProviderError, images.BadImage) as error:
            log.warning("quality check failed, the picture is sent as it is: %s", error)
            return [], Cost()
        return [name for name in FLAWS if answer.get(name) == "changed"], parse_cost(reply)


def serious(found: list[str]) -> bool:
    return any(fault.split()[0] in SERIOUS for fault in found)  # "body 29% -> 40%" is a body fault


def _message_text(reply: dict) -> str:
    try:
        return reply["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ProviderError("bad", "unexpected reply shape") from None


def _json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(match.group(0)) if match else {}
    except ValueError:
        return {}


def parse_box(box) -> tuple[float, float, float, float] | None:
    """[ymin, xmin, ymax, xmax] scaled 0-1000 as (left, top, right, bottom) 0-1, or None if it makes no sense."""
    try:
        top, left, bottom, right = (float(v) / 1000 for v in box)
    except (TypeError, ValueError):
        return None
    inside = min(top, left) >= 0 and max(bottom, right) <= 1
    return (left, top, right, bottom) if inside and right - left >= 0.05 and bottom - top >= 0.1 else None


def parse_verdict(text: str) -> Verdict:
    """Fail closed: anything unreadable or unknown counts as a problem."""
    data = _json(text)
    person, garment = data.get("person"), data.get("garment")
    if person != "ok" and person not in PERSON_PROBLEMS:
        raise ProviderError("bad", "check reply not understood")
    if garment != "ok" and garment not in GARMENT_PROBLEMS:
        raise ProviderError("bad", "check reply not understood")
    return Verdict(person, garment, body=parse_box(data.get("body")), item=parse_box(data.get("item")))


def parse_image(reply: dict) -> bytes:
    try:
        url = reply["choices"][0]["message"]["images"][0]["image_url"]["url"]
        header, _, payload = url.partition(",")
        if not header.startswith("data:image/") or not payload:
            raise ValueError
        return base64.b64decode(payload, validate=True)
    except (KeyError, IndexError, TypeError, ValueError):
        raise ProviderError("bad", "no image in reply") from None


def parse_cost(reply: dict) -> Cost:
    """Read AvalAI's `estimated_cost` ({"unit": USD, "irt": toman}); missing or odd means unknown (zero)."""
    try:
        cost = reply["estimated_cost"]
        return Cost(float(cost["unit"]), round(float(cost["irt"])))
    except (KeyError, TypeError, ValueError):
        return Cost()
