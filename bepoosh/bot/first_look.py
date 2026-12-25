"""The first look at a customer's own photo, the moment it arrives, and going on against our advice.

It must never stand in the way: when the look itself fails, the customer goes on and the job looks again.
"""
from __future__ import annotations

import json
import logging
import secrets
import time
from collections import Counter
from dataclasses import dataclass, field

from .. import texts
from ..ai.first_look import look_at_person
from ..ai.photos import BadImage, prepare
from ..ai.replies import Check, ProviderError
from ..db.base import PERSON_TTL, day_start
from ..messenger import MessengerError
from .menu import button
from .steps import CANCEL, PERSON, Steps

log = logging.getLogger("bepoosh")
LOOKS_PER_DAY = 10  # paid looks per account for photos that may never become a try-on; after that only the job looks


@dataclass(frozen=True)
class Held:
    """Photos we advised against, waiting for "go on with this one". In memory only, as long as the person's photo."""
    person: str
    at: float  # when the photo of the person arrived
    check: Check | None = None  # of the person, if the AI has seen it
    garment: str = ""  # empty: the advice came before there was a garment
    accept: bool = False  # the customer had already gone on against our advice when we asked for a piece
    want: str = ""  # the piece they chose before we advised against the photo
    token: str = field(default_factory=lambda: secrets.token_hex(4))


class FirstLook(Steps):
    def new_person(self, user_id: int, file_id: str, accept: bool = False) -> None:
        """Remember the photo at once, so that a garment sent right behind it finds it, then look at it."""
        self.db.set_person(user_id, file_id)
        if not self.may_look(user_id):
            return self.api.send(user_id, texts.GOT_PERSON, self.next_step(user_id) + [CANCEL])
        self._safe_send(user_id, texts.LOOKING)
        self.quick.submit(self.look, user_id, file_id, accept)

    def may_look(self, user_id: int) -> bool:
        today = round(day_start())
        if self._looks_day != today:
            self._looks_day, self._looks = today, Counter()
        self._looks[user_id] += 1
        return self._looks[user_id] <= LOOKS_PER_DAY

    def waiting_for_look(self, user_id: int, file_id: str) -> bool:
        """False if the photo was replaced, or a try-on has begun with it: then the job looks and answers."""
        user = self.db.user(user_id)
        return (user["person_file"] == file_id and user["person_check"] is None
                and self._working.get(user_id) != file_id)

    def look(self, user_id: int, file_id: str, accept: bool) -> None:
        """Runs in a worker thread."""
        if not self.waiting_for_look(user_id, file_id):
            return
        check, result, notice, buttons = None, "error", texts.GOT_PERSON, []
        try:
            check = look_at_person(self.ai, prepare(self.api.download(file_id)), accept)
            self.db.add_look_cost(check.cost.toman)
        except BadImage:
            result, notice = "unreadable", texts.UNREADABLE
        except ProviderError as error:
            log.error("first look: %s", error)
            if error.kind == "account":
                self.alert("account", f"AvalAI refused the key or credit: {error}"[:300])
        except MessengerError as error:
            log.warning("first look: %s", error)
        except Exception:
            log.exception("first look crashed")
        if not self.waiting_for_look(user_id, file_id):
            return
        arrived = self.db.user(user_id)["person_at"]
        if check:
            result = check.problem if check.problem != "ok" else check.advice or "ok"
        if check and check.fine:
            self.keep_check(user_id, file_id, check)
            notice = texts.PERSON_GOOD
        elif check and check.problem == "ok":
            notice, buttons = texts.better_person(check.advice), self.hold(
                user_id, Held(file_id, arrived, known(check)))
        elif check:
            notice = texts.OWN_PROBLEMS[check.problem]
        if notice not in (texts.GOT_PERSON, texts.PERSON_GOOD):
            self.db.forget_person(user_id, file_id)
            buttons += self.ask_again(user_id, PERSON)
        else:
            buttons = self.next_step(user_id) + [CANCEL]
        self._safe_send(user_id, notice, buttons)
        try:
            self.db.add_look(user_id, result)  # last: a record that fails must not cost the customer the answer
        except Exception:
            log.exception("first look not recorded: %s", result)

    def keep_check(self, user_id: int, file_id: str, check: Check) -> None:
        self.db.keep_check(user_id, file_id, json.dumps({"box": check.box, "warned": check.warned, "low": check.low}))

    def hold(self, user_id: int, held: Held) -> list:
        """Keep the photos and return the button that goes on with them."""
        self._held[user_id] = held
        return [[button(texts.BTN_ANYWAY, f"anyway:{held.token}")]]

    def hold_choice(self, user_id: int, held: Held) -> list:
        """Keep the photos and return the buttons that say which piece of the outfit to try on."""
        self._held[user_id] = held
        return [[button(label, f"piece:{want}:{held.token}")] for want, label in texts.PIECES.items()]

    def held(self, user_id: int) -> Held | None:
        held = self._held.get(user_id)
        return held if held and time.time() - held.at <= PERSON_TTL else None

    def drop_held(self, user_id: int) -> None:
        self._held.pop(user_id, None)


def known(check: Check) -> Check | None:
    """What is left to remember when the customer goes on: the advice was heard and the look was paid."""
    return Check(box=check.box, warned=bool(check.advice) or check.warned, low=check.low) if check.safe else None


def read_check(user) -> Check | None:
    """The stored first look of the account's photo, or None if nobody has looked yet."""
    if user["person_check"] is None:
        return None
    kept = json.loads(user["person_check"])
    return Check(box=tuple(kept["box"]) if kept["box"] else None, warned=kept["warned"], low=kept.get("low", ""))
