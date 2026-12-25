"""What every part of the bot uses: settings, database, AI, the messenger, and messages to people and the admin."""
from __future__ import annotations

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from ..accounts import BALE, account_id, platform_of
from ..ai.provider import Provider
from ..config import Config
from ..db import DB
from ..messenger import Hub, Messenger

log = logging.getLogger("bepoosh")


class Base:
    def __init__(self, config: Config, api: Messenger, db: DB, ai: Provider, username: str = "bepoosh_bot",
                 platform: str = BALE, hub: Hub | None = None):
        self.platform, self.hub = platform, hub or Hub()
        self.hub.clients[platform] = api
        if username:
            self.hub.names[platform] = username
        if config.admin_id:
            self.hub.admins.append(config.admin_id)
        if config.wallet_token:
            self.hub.payers.append(platform)
        self._pending: dict[int, str] = {}  # panel questions waiting for the admin's answer
        self.cfg, self.api, self.db, self.ai = config, api, db, ai
        self.pool = ThreadPoolExecutor(max_workers=config.workers)
        self.quick = ThreadPoolExecutor(max_workers=1)  # first looks, which must not wait behind whole try-ons
        self._working: dict[int, str] = {}  # account -> the photo of the person in its open job
        self._held, self._unsorted = self.hub.held, self.hub.unsorted
        self._waiting_for: dict[int, str] = {}  # account -> whose photo comes next: steps.PERSON or steps.ITEM
        self._looks, self._looks_day = Counter(), 0  # first looks per account today
        self._unbalanced: set[int] = set()  # wallets already reported

    def account(self, raw: int) -> int:
        return account_id(self.platform, raw)

    def is_admin(self, user_id: int) -> bool:
        return self.cfg.admin_id is not None and user_id == self.cfg.admin_id

    def _safe_send(self, user_id: int, text: str, buttons: list | None = None) -> None:
        self.hub.send(user_id, text, buttons)

    def tell(self, account: int, text: str) -> None:
        """Message any account. The other messenger is used from the pool: if it hangs, this one goes on."""
        if platform_of(account) == self.platform:
            self._safe_send(account, text)
        else:
            self.pool.submit(self.hub.send, account, text)

    def alert(self, key: str, text: str) -> None:
        """Tell the admin on every messenger, at most once per hour per kind."""
        log.error("ALERT %s", text)
        if self.hub.admins and not self.hub.muted(key):
            for admin in self.hub.admins:
                self.tell(admin, "⚠️ " + text[:500])
