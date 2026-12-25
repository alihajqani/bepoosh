"""One try-on from two photos to the finished one: check, make, compare, and make once more if it came out wrong."""
from __future__ import annotations

import logging
from dataclasses import replace

from .first_look import look_at_item, look_at_person, too_short
from .framing import View, hide_face
from .provider import Provider
from .quality import FLAWS, NEVER, serious
from .replies import Check, Cost, ProviderError, TryOn

log = logging.getLogger("bepoosh")
PICTURES = 2  # a try-on that comes out wrong is made once more, then sent if its faults are small, or refunded


class NotGood(Exception):
    """No picture of this try-on was close enough to the real person."""


class Fitting:
    """`cost` and `made` grow with every request, so they are right even when a later one fails."""

    def __init__(self, ai: Provider, name: str):
        self._ai, self._name = ai, name
        self.cost = Cost()
        self.made = 0  # pictures
        self.best: TryOn | None = None  # the picture without a serious fault, and of two the one with fewer faults
        self.poor: TryOn | None = None  # the latest one with a fault that only a warned customer gets
        self.person = self.item = Check()  # what the first look said
        self.choose = False  # the item's photo shows an outfit, and the customer has to say which piece

    @property
    def sent(self) -> TryOn | None:
        return self.best or self.poor

    def check(self, person: bytes, garment: bytes, seen: Check | None = None, accept: bool = False,
              want: str = "") -> bool:
        """Can we make a good picture of these two? If not, `person` or `item` says why, or `choose` is set.

        Both photos must come from `photos.prepare`. `seen`: the person was looked at before. `accept`: the customer
        goes on against our advice. `want`: the piece of an outfit they chose.
        """
        self._person, self._garment = person, garment
        self.person = seen or look_at_person(self._ai, person, accept)
        self.cost += self.person.cost
        if not self.person.fine:
            return False
        self.item = look_at_item(self._ai, garment, accept, want)
        self.cost += self.item.cost
        self._garment = hide_face(garment, self.item.face)
        if not self.item.fine:
            return False
        if self.item.pieces:
            self.choose = True
        elif not self.person.warned and too_short(self.person, self.item):
            self.person = replace(self.person, advice="half")
        return self.person.fine and not self.choose

    def make(self) -> bytes:
        """The customer's whole photo with the item on; call it after a good `check`."""
        view = View(self._person, self.person.box)
        faults: list[str] = []
        fewest = len(FLAWS) + 1  # faults in `best`
        warned = self.person.warned or self.item.warned
        while self.made < PICTURES:
            try:
                result = self._ai.try_on(view.photo, self._garment, view.body, self.item, faults)
            except ProviderError as error:
                if not self.sent:
                    raise
                log.warning("%s: second try failed, the first picture is sent: %s", self._name, error)
                break
            self.made += 1
            self.cost += result.cost
            faults, price = self._ai.flaws(view.photo, result.image, self._garment, view.body, warned,
                                           self.item.want)
            self.cost += price
            if not serious(faults):
                if len(faults) <= fewest:
                    self.best, fewest = result, len(faults)
            elif warned and not serious(faults, NEVER):
                self.poor = result
            if not faults:
                break
            log.warning("%s: picture %s is not good enough: %s", self._name, self.made, ", ".join(faults))
        if not self.sent:
            raise NotGood("quality: " + ", ".join(faults))
        return view.put_back(self.sent.image)
