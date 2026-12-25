"""The connection, transactions, and finding the wallet of an account."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from ..accounts import BALE
from .schema import ADDED_COLUMNS, SCHEMA

log = logging.getLogger("bepoosh")
DAY = 24 * 3600
PERSON_TTL = 600  # seconds a customer's photo is remembered; texts.py tells them so
PLAN_SECONDS = 30 * DAY
TEHRAN = 3.5 * 3600  # UTC+3:30 all year: Iran dropped daylight saving time in 2022


def day_start() -> float:
    """Last midnight in Tehran. The bot tells people "today" and "tomorrow", so limits follow their day."""
    now = time.time()
    return now - (now + TEHRAN) % DAY


class Base:
    def __init__(self, path: str, free_trials: int = 2, commission_percent: int = 20,
                 commission_days: int = 180, shop_user_limit: int = 3):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._free_trials = free_trials
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._percent, self._ref_seconds = commission_percent, commission_days * DAY
        self._shop_user_limit = shop_user_limit
        for table, columns in ADDED_COLUMNS.items():
            have = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            for column in columns:
                if column.split()[0] not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        self._add_accounts()

    def _add_accounts(self) -> None:
        """Give every user from before Telegram their Bale account."""
        with self._tx() as c:
            c.execute("INSERT OR IGNORE INTO accounts(id, user_id, created_at, consent_at, person_file, person_at) "
                      "SELECT id, id, created_at, consent_at, person_file, person_at FROM users")
            c.execute("UPDATE users SET person_file=NULL, person_at=NULL WHERE person_file IS NOT NULL")
            shared = c.execute("SELECT COUNT(*) FROM users u JOIN phones p USING(phone) "
                               "WHERE p.user_id<>u.id").fetchone()[0]
        if shared:
            log.warning("%s old wallets share a phone with another wallet; they were left apart", shared)

    @contextmanager
    def _tx(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _one(self, sql: str, *args):
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    @staticmethod
    def _wallet(c, account: int) -> int:
        """The wallet this account uses. An account we have not met yet will start with one of its own id."""
        row = c.execute("SELECT user_id FROM accounts WHERE id=?", (account,)).fetchone()
        return row["user_id"] if row else account

    @staticmethod
    def _offset_key(platform: str) -> str:
        return "offset" if platform == BALE else f"offset:{platform}"

    def offset(self, platform: str = BALE) -> int | None:
        row = self._one("SELECT value FROM meta WHERE key=?", self._offset_key(platform))
        return int(row["value"]) if row else None

    def set_offset(self, value: int, platform: str = BALE) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (self._offset_key(platform), str(value)))
