"""What the bots of one process share: how to reach any account, each bot's public link, and muted alerts."""
from __future__ import annotations

import logging
import threading
import time

from .. import texts
from ..accounts import BALE, TELEGRAM, platform_of
from .client import MessengerError

log = logging.getLogger("bepoosh")
SITES = {BALE: "https://ble.ir/", TELEGRAM: "https://t.me/"}


class Hub:
    def __init__(self):
        self.clients: dict = {}  # platform -> API client
        self.names: dict[str, str] = {}  # platform -> bot username, once known
        self.admins: list[int] = []
        self.payers: list[str] = []  # platforms where the wallet can be topped up
        self.held: dict = {}  # account -> photos that wait for "go on with this one" (bot/first_look.py)
        self.unsorted: dict = {}  # token -> a photo that waits for "is this you or a garment?" (bot/steps.py)
        self.helped: dict[int, float] = {}  # wallet -> when it last asked for support (bot/support.py)
        self._alerted: dict[str, float] = {}
        self._lock = threading.Lock()

    def send(self, account: int, text: str, buttons: list | None = None) -> bool:
        """Best effort, on whichever messenger the account belongs to. True if it arrived there."""
        client = self.clients.get(platform_of(account))
        if not client:
            log.warning("no messenger for %s", account)
            return False
        try:
            client.send(account, text, buttons)
            return True
        except MessengerError as error:
            log.warning("send to %s failed: %s", account, error)
            return False

    def muted(self, key: str) -> bool:
        """True if this alert already went out within the hour, so an outage cannot flood the chat."""
        with self._lock:
            if time.time() - self._alerted.get(key, 0) < 3600:
                return True
            self._alerted[key] = time.time()
            return False

    def links(self, code: str) -> str:
        """The shop link, one line per messenger; without names when there is only one."""
        links = {p: f"{SITES[p]}{name}?start={code}" for p, name in dict(self.names).items()}
        if len(links) == 1:
            return next(iter(links.values()))
        return "\n".join(f"{texts.PLATFORMS[p]}: {link}" for p, link in links.items())

    def pay_link(self, platform: str) -> str | None:
        """Another bot where people can pay, for a messenger that has no payment of its own."""
        return next((SITES[p] + self.names[p] for p in self.payers if p != platform and p in self.names), None)
