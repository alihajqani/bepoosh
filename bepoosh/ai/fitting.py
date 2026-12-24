"""One try-on from two photos to the finished one: check, make, compare, and make once more if it came out wrong."""
from __future__ import annotations

import logging

from .framing import View
from .provider import Provider
from .quality import serious
from .replies import Cost, ProviderError, TryOn, Verdict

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
        self.best: TryOn | None = None  # the latest picture without a serious fault

    def check(self, person: bytes, garment: bytes) -> Verdict:
        """Are these photos something we may work on? Both must come from `photos.prepare`."""
        self._person, self._garment = person, garment
        self._verdict = self._ai.check(person, garment)
        self.cost += self._verdict.cost
        return self._verdict

    def make(self) -> bytes:
        """The customer's whole photo with the item on; call it after a good `check`."""
        view = View(self._person, self._verdict.body)
        faults: list[str] = []
        while self.made < PICTURES:
            try:
                result = self._ai.try_on(view.photo, self._garment, view.body_width, self._verdict.item)
            except ProviderError as error:
                if not self.best:
                    raise
                log.warning("%s: second try failed, the first picture is sent: %s", self._name, error)
                break
            self.made += 1
            self.cost += result.cost
            faults, price = self._ai.flaws(view.photo, result.image, self._garment, view.body_width)
            self.cost += price
            if not serious(faults):
                self.best = result
            if not faults:
                break
            log.warning("%s: picture %s is not good enough: %s", self._name, self.made, ", ".join(faults))
        if not self.best:
            raise NotGood("quality: " + ", ".join(faults))
        return view.put_back(self.best.image)
