"""AvalAI client: a safety check on the two photos, the try-on image, then a check that it is still the same person."""
from __future__ import annotations

import base64
import logging
import threading
import time
from collections import deque
from dataclasses import replace

import requests

from . import quality
from .framing import fit_item
from .photos import BadImage, Box, nearest_ratio, prepare
from .prompts import CHECK_PROMPT, QUALITY_PROMPT, TRY_ON_PROMPT
from .replies import (Cost, ProviderError, TryOn, Verdict, message_text, parse_cost, parse_image, parse_verdict,
                      read_json)

log = logging.getLogger("bepoosh")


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
        verdict = parse_verdict(message_text(reply))
        return replace(verdict, cost=parse_cost(reply))

    def try_on(self, person: bytes, garment: bytes, body_width: float | None = None,
               item: Box | None = None) -> TryOn:
        if body_width:
            garment = fit_item(garment, person, body_width, item)
        reply = self._post({
            "model": self.image_model,
            "modalities": ["image", "text"],
            "generationConfig": {"imageConfig": {"aspectRatio": nearest_ratio(person)}},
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
        found = quality.flaws(person, picture, body_width)
        if found:
            return found, Cost()
        try:
            reply = self._post({
                "model": self.vision_model,
                "temperature": 0,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": QUALITY_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url(person)}},
                    {"type": "image_url", "image_url": {"url": data_url(prepare(picture))}},
                    {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
            }, timeout=60)
            answer = read_json(message_text(reply))
        except (ProviderError, BadImage) as error:
            log.warning("quality check failed, the picture is sent as it is: %s", error)
            return [], Cost()
        return [name for name in quality.FLAWS if answer.get(name) == "changed"], parse_cost(reply)
