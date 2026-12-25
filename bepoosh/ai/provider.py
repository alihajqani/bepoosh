"""AvalAI client: a cheap check of each photo, the try-on image, then a check that it is still the same person."""
from __future__ import annotations

import base64
import logging
import time
from collections.abc import Sequence
from dataclasses import replace

import requests

from . import quality
from .framing import fit_item
from .keys import Key, Keys
from .photos import BadImage, Box, nearest_ratio, prepare
from .prompts import PERSON_PROMPT, item_prompt, quality_prompt, try_on_prompt
from .replies import Check, Cost, ProviderError, TryOn, message_text, parse_check, parse_cost, parse_image, read_json

log = logging.getLogger("bepoosh")


def data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def out_of_credit(response: requests.Response) -> bool:
    """AvalAI says so with 429, which otherwise means "too many requests, try again"."""
    return response.status_code == 429 and any(
        code in response.text for code in ("insufficient_quota", "quota_exceeded"))


class Provider:
    def __init__(self, key: str, base: str, image_model: str, vision_model: str,
                 session: requests.Session | None = None, rpm: int = 0, picture_credit: int = 15_000):
        """`key`: one AvalAI key, or several separated by commas."""
        self._base = base
        self.image_model, self.vision_model = image_model, vision_model
        self._http = session or requests.Session()
        self.keys = Keys(key, base.removesuffix("/v1") + "/user/v1/credit", self._http, rpm, picture_credit)

    def _post(self, body: dict, timeout: float, resend_after_timeout: bool = True) -> dict:
        """One request, tried twice. A key that AvalAI refuses was not billed, so the next key does not count as a try.

        The per-minute limit is the image model's; the vision model's own is 30 times higher.
        """
        last: ProviderError | None = None
        refused: set[Key] = set()
        attempt = 0
        while attempt < 2:
            try:
                key = self.keys.pick(body["model"], body["model"] == self.image_model, refused)
            except ProviderError as error:
                raise last or error from None
            try:
                response = self._http.post(
                    f"{self._base}/chat/completions", json=body, timeout=timeout,
                    headers={"Authorization": f"Bearer {key.secret}"})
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
                detail = f"HTTP {response.status_code} {response.text[:200]}".replace(key.secret, "***")
                if response.status_code in (401, 402, 403) or out_of_credit(response):
                    last = ProviderError("account", detail)
                    self.keys.refused(key, detail)
                    refused.add(key)
                    continue
                if response.status_code == 400 and body.pop("generationConfig", None):
                    log.warning("AvalAI refused the frame shape, sending without it: %s", detail)
                    return self._post(body, timeout, resend_after_timeout)
                if response.status_code not in (429, 500, 502, 503, 504):
                    raise ProviderError("bad", detail)
                last = ProviderError("busy", detail)
            attempt += 1
            if attempt < 2:
                time.sleep(3)
        raise last  # type: ignore[misc]

    def check_person(self, photo: bytes) -> Check:
        return self._check(photo, PERSON_PROMPT, "person")

    def check_item(self, photo: bytes, want: str = "") -> Check:
        """`want`: the piece of an outfit that the customer chose, a key of `prompts.PIECES`."""
        return self._check(photo, item_prompt(want), "garment")

    def _check(self, photo: bytes, prompt: str, kind: str) -> Check:
        reply = self._post({
            "model": self.vision_model,
            "temperature": 0,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url(photo)}}]}],
        }, timeout=30)
        return replace(parse_check(message_text(reply), kind), cost=parse_cost(reply))

    def try_on(self, person: bytes, garment: bytes, body: Box | None = None, item: Check | None = None,
               faults: Sequence[str] = ()) -> TryOn:
        """`body`: where it is in the photo. `item`: what the first look saw. `faults`: of the picture before."""
        if body:
            garment = fit_item(garment, person, body[2] - body[0], item and item.box)
        reply = self._post({
            "model": self.image_model,
            "modalities": ["image", "text"],
            "generationConfig": {"imageConfig": {"aspectRatio": nearest_ratio(person)}},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": try_on_prompt(body, faults, bool(item and item.worn), item.want if item else "")},
                {"type": "image_url", "image_url": {"url": data_url(person)}},
                {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
        }, timeout=150, resend_after_timeout=False)  # it may have been made and billed: do not pay twice
        return TryOn(parse_image(reply), parse_cost(reply))

    def flaws(self, person: bytes, picture: bytes, garment: bytes, body: Box | None = None,
              ask_anyway: bool = False, want: str = "") -> tuple[list[str], Cost]:
        """What is wrong with a finished try-on, and what asking cost. Empty when nothing was found.

        The vision model misses a body that grew wider, so pixels decide that, and lost legs, for free and first.
        If the check itself fails, the picture counts as good: it is already made and paid for.
        `ask_anyway`: a fault found by pixels does not settle it, because this picture may be sent all the same.
        """
        found = quality.flaws(person, picture, body, garment)
        if found and not ask_anyway:
            return found, Cost()
        try:
            reply = self._post({
                "model": self.vision_model,
                "temperature": 0,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": quality_prompt(want)},
                    {"type": "image_url", "image_url": {"url": data_url(person)}},
                    {"type": "image_url", "image_url": {"url": data_url(prepare(picture))}},
                    {"type": "image_url", "image_url": {"url": data_url(garment)}}]}],
            }, timeout=60)
            answer = read_json(message_text(reply))
        except (ProviderError, BadImage) as error:
            log.warning("quality check failed, the picture is sent as it is: %s", error)
            return found, Cost()
        return found + quality.judged(answer), parse_cost(reply)
