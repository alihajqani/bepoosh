"""The two steps of a try-on, each opened by its own button: the customer's photo, then the photo of the item.

So it is known whose photo arrives. A photo that comes without a step is not refused but asked about.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from .. import texts
from ..db.base import PERSON_TTL
from .menu import Menu, button

PERSON, ITEM = "person", "item"
CANCEL = [button(texts.M_CANCEL, "cmd:/cancel")]  # a row of buttons


@dataclass(frozen=True)
class Unsorted:
    """A photo that waits for "is this you or a garment?". In memory only, as long as a photo of a person."""
    account: int
    file: str
    at: float


class Steps(Menu):
    def ask(self, user_id: int, role: str) -> None:
        """Open a step: the next photo is taken as `role`."""
        if role == ITEM:
            user = self.db.user(user_id)
            if user["person_file"]:
                self._waiting_for[user_id] = ITEM
                return self.api.send(user_id, texts.ASK_ITEM, [CANCEL])
            return self.ask_person(user_id, texts.RAN_OUT if user["person_at"] else texts.PERSON_FIRST)
        self.ask_person(user_id)

    def ask_person(self, user_id: int, why: str = "") -> None:
        self._waiting_for[user_id] = PERSON
        self.api.send(user_id, why + texts.ASK_PERSON, [CANCEL])

    def ask_again(self, user_id: int, role: str) -> list:
        """We have just asked for another photo: open its step and return the buttons for that message.

        Without the person nothing else can go on; an item gives way to a step the customer opened meanwhile.
        """
        if role == PERSON:
            self._waiting_for[user_id] = PERSON
        else:
            self._waiting_for.setdefault(user_id, ITEM)
        return [CANCEL]

    def next_step(self, user_id: int) -> list:
        """The button that goes on from here."""
        label = texts.M_ITEM if self.db.user(user_id)["person_file"] else texts.M_ME
        return [[button(label, "cmd:" + texts.MENU_COMMANDS[label])]]

    def ask_which(self, user_id: int, file_id: str) -> None:
        token = secrets.token_hex(4)
        self._unsorted[token] = Unsorted(user_id, file_id, time.time())
        self.api.send(user_id, texts.WHICH, [[button(texts.BTN_IS_ME, f"which:{PERSON}:{token}"),
                                              button(texts.BTN_IS_ITEM, f"which:{ITEM}:{token}")], CANCEL])

    def sort_photo(self, user_id: int, data: str) -> None:
        """The answer, "person:TOKEN" or "item:TOKEN". The photo is kept until it could be used."""
        role, _, token = data.partition(":")
        photo = self._unsorted.get(token)
        if not photo or photo.account != user_id or time.time() - photo.at > PERSON_TTL or role not in (PERSON, ITEM):
            return self.api.send(user_id, texts.PHOTO_GONE, self.next_step(user_id))
        if self.take(user_id, role, photo.file):
            self._unsorted.pop(token, None)

    def take(self, user_id: int, role: str, file_id: str) -> bool:
        raise NotImplementedError  # TryOns: what happens with the photo; False if it could not be used now

    def cancel(self, user_id: int) -> None:
        making = user_id in self._working
        self.close_steps(user_id)
        text = texts.CANCEL_LATE if making else texts.cancelled(bool(self.db.user(user_id)["person_file"]))
        self.api.send(user_id, text, markup=self.keyboard(user_id))

    def close_steps(self, user_id: int) -> None:
        """Forget what we were waiting for and the photos that wait for an answer."""
        self._waiting_for.pop(user_id, None)
        self._held.pop(user_id, None)
        for token, photo in list(self._unsorted.items()):
            if photo.account == user_id:
                self._unsorted.pop(token, None)

    def forget_unanswered(self) -> None:
        now = time.time()
        for photos in (self._held, self._unsorted):
            for key, photo in list(photos.items()):
                if now - photo.at > PERSON_TTL:
                    photos.pop(key, None)
