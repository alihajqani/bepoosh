"""Reading AvalAI's answers. Anything unreadable is an error, never a guess."""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass

from .photos import Box

# What the first look can say about the photo of the person and of the garment.
PROBLEMS = {"person": {"none", "multiple", "minor", "explicit"}, "garment": {"none", "underwear", "explicit"}}
ADVICE = {"person": {"cut", "turned", "covered", "unclear"}, "garment": {"several", "cut", "covered", "unclear"}}
LOWEST = ("waist", "hips", "thighs", "knees", "feet")  # the lowest part of the person that a photo shows
COVERS = ("upper", "legs", "feet", "other")  # what the item is worn on
FREE_ADVICE = {"small", "dark", "blurry"}  # found without AI, so such a photo was not checked for problems yet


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
class Check:
    """What the first look saw in one photo."""
    problem: str = "ok"  # anything else: we may not or cannot work on it
    advice: str = ""  # it can be used, but a better photo would give a better picture
    box: Box | None = None  # where the person or the garment is: left, top, right, bottom (0-1), if known
    cost: Cost = Cost()
    worn: bool = False  # the item is on another person
    face: Box | None = None  # that person's face, to be covered
    pieces: bool = False  # the photo shows an outfit of several pieces: only the customer knows which one is meant
    want: str = ""  # the piece the customer chose, a key of prompts.PIECES
    covers: str = ""  # one of COVERS, if known
    low: str = ""  # for a photo of the person: one of LOWEST, if known
    warned: bool = False  # the customer heard our advice and went on: they get and pay for the picture, good or not

    @property
    def fine(self) -> bool:
        return self.problem == "ok" and not self.advice

    @property
    def safe(self) -> bool:
        """The AI has seen it and found no problem, whatever we advise about it."""
        return self.problem == "ok" and self.advice not in FREE_ADVICE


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


def parse_box(box, width: float = 0.05, height: float = 0.1) -> Box | None:
    """[ymin, xmin, ymax, xmax] scaled 0-1000 as (left, top, right, bottom) 0-1.

    None if it makes no sense or is smaller than `width` x `height`.
    """
    try:
        top, left, bottom, right = (float(v) / 1000 for v in box)
    except (TypeError, ValueError):
        return None
    inside = min(top, left) >= 0 and max(bottom, right) <= 1
    return (left, top, right, bottom) if inside and right - left >= width and bottom - top >= height else None


def parse_check(text: str, kind: str) -> Check:
    """`kind`: "person" or "garment". An unknown problem is an error (fail closed), unknown advice is no advice."""
    data = read_json(text)
    problem, advice = data.get(kind), data.get("photo")
    if not isinstance(problem, str) or problem != "ok" and problem not in PROBLEMS[kind]:
        raise ProviderError("bad", "check reply not understood")
    known = isinstance(advice, str) and advice in ADVICE[kind]
    return Check(problem, advice if known else "", parse_box(data.get("box")), worn=data.get("worn") == "yes",
                 face=parse_box(data.get("face"), 0.01, 0.01), pieces=data.get("pieces") == "several",
                 covers=data["covers"] if data.get("covers") in COVERS else "",
                 low=data["low"] if data.get("low") in LOWEST else "")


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
