"""Reading AvalAI's answers. Anything unreadable is an error, never a guess."""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass

from .photos import Box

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
    body: Box | None = None  # the customer: left, top, right, bottom (0-1), if known
    item: Box | None = None  # the garment in its own photo, the same way

    @property
    def ok(self) -> bool:
        return self.person == "ok" and self.garment == "ok"


@dataclass(frozen=True)
class TryOn:
    image: bytes
    cost: Cost = Cost()


def message_text(reply: dict) -> str:
    try:
        return reply["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ProviderError("bad", "unexpected reply shape") from None


def read_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(match.group(0)) if match else {}
    except ValueError:
        return {}


def parse_box(box) -> Box | None:
    """[ymin, xmin, ymax, xmax] scaled 0-1000 as (left, top, right, bottom) 0-1, or None if it makes no sense."""
    try:
        top, left, bottom, right = (float(v) / 1000 for v in box)
    except (TypeError, ValueError):
        return None
    inside = min(top, left) >= 0 and max(bottom, right) <= 1
    return (left, top, right, bottom) if inside and right - left >= 0.05 and bottom - top >= 0.1 else None


def parse_verdict(text: str) -> Verdict:
    """Fail closed: anything unreadable or unknown counts as a problem."""
    data = read_json(text)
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


def parse_credit(balance: dict | None, model: str) -> int | None:
    """Toman that this model can use, or None if unknown.

    `remaining_irt` leaves gifts out; `total_unit` (USD) has them. A package counts only for the models it names.
    """
    try:
        toman = float(balance["total_unit"]) * float(balance["exchange_rate"])
        for package in (balance.get("credit_sources") or {}).get("packages") or []:
            if model in ((package.get("scope_details") or {}).get("api") or []):
                toman += float(package["remaining_irt"])
        return round(toman)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
