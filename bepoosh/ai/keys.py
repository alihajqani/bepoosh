"""The AvalAI keys: which one the next request uses. They take turns, and one without credit is passed over."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import requests

from .replies import ProviderError, parse_credit

log = logging.getLogger("bepoosh")
CHECK_CREDIT = 1_000  # toman; a check of the photos costs about 280
CREDIT_AGE = 60  # seconds a known balance is good enough for a cheap check; a picture always asks again
REST = 600  # a key that AvalAI refused is left alone this long, if there is another


def split_keys(text: str) -> tuple[str, ...]:
    """Comma separated, without doubles."""
    return tuple(dict.fromkeys(key.strip() for key in text.split(",") if key.strip()))


class RateLimit:
    """Sliding window: at most `per_minute` requests in any 60 seconds, shared by all threads."""

    def __init__(self, per_minute: int):
        self._max, self.times, self._lock = per_minute, deque(), threading.Lock()

    def pause(self) -> float:
        """Seconds until the next request may go; 0 = now."""
        with self._lock:
            return self._pause()

    def take(self) -> float:
        """Like `pause`, and when it is 0 the place is taken."""
        with self._lock:
            pause = self._pause()
            if not pause and self._max > 0:
                self.times.append(time.monotonic())
            return pause

    def _pause(self) -> float:
        now = time.monotonic()
        while self.times and now - self.times[0] >= 60:
            self.times.popleft()
        return 60 - (now - self.times[0]) if 0 < self._max <= len(self.times) else 0


class Key:
    def __init__(self, secret: str, name: str, rpm: int):
        self.secret, self.name = secret, name  # the name is for logs and alerts, the secret never is
        self.limit = RateLimit(rpm)
        self.balance: dict | None = None  # AvalAI's last answer
        self.asked_at = self.rest_until = 0.0
        self.reported = False


class Keys:
    def __init__(self, keys: str, credit_url: str, http: requests.Session, rpm: int, picture_credit: int):
        secrets = split_keys(keys)
        self.all = [Key(k, f"key {i} of {len(secrets)}", rpm) for i, k in enumerate(secrets, 1)]
        self.report = lambda key, text: log.warning(text)  # the bot replaces it with an alert to the admin
        self._url, self._http, self._picture_credit = credit_url, http, picture_credit
        self._next = 0

    def pick(self, model: str, picture: bool, tried: set[Key]) -> Key:
        """The next key with credit, after waiting for a place in its minute if this is a picture."""
        while True:
            start = self._next
            turn = [k for k in self.all[start:] + self.all[:start] if k not in tried]
            # A resting key is the last resort: with a single key there is nothing else to try.
            turn.sort(key=lambda k: k.rest_until > time.time())
            pauses = []
            for key in turn:
                if pauses and key.rest_until > time.time():
                    break  # better to wait for a good key
                pause = key.limit.pause() if picture else 0
                if not pause:
                    if not self._has_credit(key, model, picture):
                        continue
                    pause = key.limit.take() if picture else 0
                if not pause:
                    self._next = (self.all.index(key) + 1) % len(self.all)
                    return key
                pauses.append(pause)
            if not pauses:
                raise ProviderError("account", "no AvalAI key with enough credit is left")
            time.sleep(max(min(pauses), 0.05))

    def _has_credit(self, key: Key, model: str, picture: bool) -> bool:
        """An unknown balance counts as enough: AvalAI itself refuses a request it will not pay for."""
        if picture or time.time() - key.asked_at > CREDIT_AGE:
            key.asked_at = time.time()
            try:
                response = self._http.get(self._url, timeout=10, headers={"Authorization": f"Bearer {key.secret}"})
                key.balance = response.json() if response.status_code == 200 else None
            except (requests.RequestException, ValueError) as error:
                key.balance = None
                log.warning("balance of AvalAI %s is unknown: %s", key.name, type(error).__name__)
        toman = parse_credit(key.balance, model)
        if toman is None:
            return True
        if toman >= (self._picture_credit if picture else CHECK_CREDIT):
            key.reported = key.reported and key.rest_until > time.time()
            return True
        self._tell(key, f"has no credit left for a {'picture' if picture else 'check'} ({toman} toman)")
        return False

    def refused(self, key: Key, detail: str) -> None:
        """AvalAI did not accept this key: use the others for a while."""
        key.rest_until = time.time() + REST
        self._tell(key, "was refused: " + detail)

    def _tell(self, key: Key, text: str) -> None:
        if not key.reported:
            key.reported = True
            self.report(f"avalai:{key.name}", f"AvalAI {key.name} {text}")
