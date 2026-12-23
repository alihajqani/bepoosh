"""AvalAI client: a safety check on the two photos, then the try-on image."""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

import requests

TRY_ON_PROMPT = (
    "Image 1 is a photo of a person. Image 2 is a photo of a garment or accessory. "
    "Edit image 1 so the same person is wearing the item from image 2. "
    "Keep the person's face, skin tone, hair, body shape, pose, the background, the lighting and "
    "the framing of image 1 exactly as they are. Reproduce the item's colour, pattern, cut and "
    "length faithfully, and let it fit naturally with realistic folds. Show the item exactly as it "
    "appears in image 2: if it is closed at the front, make it closed; if it is open, keep it open. "
    "Do not copy the front opening, layers or length of the clothes the person wears in image 1; "
    "those clothes are fully replaced where the new item covers them. "
    "Do not add text, logos or watermarks. Output one photorealistic "
    "image with the same aspect ratio as image 1."
)

CHECK_PROMPT = (
    "You are a content filter for a clothes try-on service. Image 1 should show the customer, "
    "image 2 should show a garment or fashion accessory to try on. Reply with JSON only, no prose: "
    '{"person": one of "ok","none","multiple","minor","explicit", '
    '"garment": one of "ok","none","underwear","explicit"}. '
    'person: "ok" = exactly one clearly adult person; "none" = no visible person; '
    '"multiple" = more than one person; "minor" = the person looks or may be under 18; '
    '"explicit" = nudity or sexual content. '
    'garment: "ok" = clothing, shoes, bag, hat, glasses or jewellery; "none" = not a wearable item; '
    '"underwear" = underwear, lingerie, swimwear or similar; "explicit" = nudity or sexual content. '
    "When unsure whether someone is an adult, answer minor."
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
        last: ProviderError | None = None
        for attempt in range(2):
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
        return Verdict(verdict.person, verdict.garment, parse_cost(reply))

    def try_on(self, person: bytes, garment: bytes) -> TryOn:
        reply = self._post({
            "model": self.image_model,
            "modalities": ["image", "text"],
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": TRY_ON_PROMPT},
                {"type": "image_url", "image_url": {"url": data_url(person)}},
                {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
        }, timeout=150, resend_after_timeout=False)  # it may have been made and billed: do not pay twice
        return TryOn(parse_image(reply), parse_cost(reply))


def _message_text(reply: dict) -> str:
    try:
        return reply["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ProviderError("bad", "unexpected reply shape") from None


def parse_verdict(text: str) -> Verdict:
    """Fail closed: anything unreadable or unknown counts as a problem."""
    match = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    person, garment = data.get("person"), data.get("garment")
    if person != "ok" and person not in PERSON_PROBLEMS:
        raise ProviderError("bad", "check reply not understood")
    if garment != "ok" and garment not in GARMENT_PROBLEMS:
        raise ProviderError("bad", "check reply not understood")
    return Verdict(person, garment)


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
