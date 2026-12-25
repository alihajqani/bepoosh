"""One button for a customer who needs help: the admin gets a message with all that is needed to look into it."""
from __future__ import annotations

import time

from .. import texts
from ..db.base import TEHRAN
from .base import Base
from .menu import button

AGAIN_AFTER = 600  # seconds: further taps add nothing new
AGAIN_BLOCKED = 24 * 3600  # someone who was blocked for abuse can still ask, but not fill the admin's chat


def local_time(at: float) -> str:
    return texts.fa_time(time.strftime("%m/%d %H:%M", time.gmtime(at + TEHRAN)))


class Support(Base):
    def ask_support(self, user_id: int, sender: dict) -> None:
        """Works at every step, also before the phone is known. `sender`: the messenger's own words about them."""
        user = self.db.user(user_id)
        wait = AGAIN_BLOCKED if user["blocked"] else AGAIN_AFTER
        if time.time() - self.hub.helped.get(user["id"], 0) < wait:
            return self.api.send(user_id, texts.SUPPORT_AGAIN)
        self.hub.helped[user["id"]] = time.time()
        self.quick.submit(self.call_admins, user_id, sender)

    def call_admins(self, user_id: int, sender: dict) -> None:
        """Runs in a worker thread. The customer is told it arrived only if at least one admin has it."""
        user, reached = self.db.user(user_id), False
        name = " ".join(filter(None, (sender.get("first_name"), sender.get("last_name"))))[:60]
        text = texts.support_request(
            user_id, name, sender.get("username") or "",
            texts.user_card(user, self.db.done_count(user_id), self.db.accounts(user_id)),
            self.db.last_job(user_id), self.db.last_payment(user_id), local_time)
        for admin in self.hub.admins:
            reached = self.hub.send(admin, text, [[button(texts.A_SHOW, f"adm:show:{user_id}")]]) or reached
        if not reached:
            self.hub.helped.pop(user["id"], None)
        self._safe_send(user_id, texts.support_told(bool(user["phone"])) if reached else texts.SUPPORT_FAILED)
