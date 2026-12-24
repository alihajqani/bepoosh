"""Shops: owners, referred customers, commission and payouts, and who a plan still pays for."""
from __future__ import annotations

import sqlite3
import time

from .base import PLAN_SECONDS
from .wallets import Wallets


class Shops(Wallets):
    def add_shop(self, code: str, owner_id: int, name: str) -> bool:
        with self._tx() as c:
            owner = self._wallet(c, owner_id)
            made = c.execute("INSERT OR IGNORE INTO shops(code, owner_id, name, created_at) VALUES(?,?,?,?)",
                             (code, owner, name, time.time())).rowcount == 1
            self._drop_own_referral(c, owner)
            return made

    def add_channel_shop(self, code: str, channel: int | str, name: str, claim: str) -> None:
        """A shop known only by its channel: it has no owner until someone uses the secret claim."""
        with self._tx() as c:
            c.execute("INSERT INTO shops(code, owner_id, name, created_at, channel, claim) VALUES(?,0,?,?,?,?)",
                      (code, name, time.time(), channel, claim))

    def channel_shop(self, channel: int | str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM shops WHERE channel=?", channel)

    def claim_shop(self, claim: str, user_id: int) -> sqlite3.Row | None:
        """Make the user the owner. A claim works once."""
        with self._tx() as c:
            shop = c.execute("SELECT code FROM shops WHERE claim=? AND owner_id=0", (claim,)).fetchone()
            if not shop:
                return None
            owner = self._wallet(c, user_id)
            c.execute("UPDATE shops SET owner_id=?, claim=NULL WHERE code=?", (owner, shop["code"]))
            self._drop_own_referral(c, owner)
            return c.execute("SELECT * FROM shops WHERE code=?", (shop["code"],)).fetchone()

    def shop(self, code: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM shops WHERE code=?", code)

    def shops(self, owner_id: int | None = None) -> list[sqlite3.Row]:
        with self._lock:
            if owner_id is None:
                return self._conn.execute("SELECT * FROM shops ORDER BY created_at").fetchall()
            return self._conn.execute("SELECT * FROM shops WHERE owner_id=?",
                                      (self._wallet(self._conn, owner_id),)).fetchall()

    def refer(self, user_id: int, code: str) -> bool:
        """Credit a new user to a shop. First link wins; old users and the shop's owner do not count."""
        with self._tx() as c:
            user_id = self._wallet(c, user_id)
            return c.execute(
                "UPDATE users SET ref=?, ref_at=? WHERE id=? AND ref IS NULL AND phone IS NULL "
                "AND EXISTS(SELECT 1 FROM shops WHERE code=? AND owner_id<>?)",
                (code, time.time(), user_id, code, user_id)).rowcount == 1

    def shop_report(self, code: str) -> dict[str, int]:
        one = lambda sql: self._one(sql, code)[0] or 0  # noqa: E731
        earned = (one("SELECT SUM(commission) FROM payments WHERE ref=?")
                  + one("SELECT SUM(commission) FROM jobs WHERE ref=?"))
        paid = one("SELECT SUM(toman) FROM payouts WHERE code=?")
        return {"users": one("SELECT COUNT(*) FROM users WHERE ref=? AND phone IS NOT NULL"),
                "sponsored": one("SELECT COUNT(*) FROM jobs WHERE shop=? AND status='done'"),
                "earned": earned, "paid": paid, "due": earned - paid}

    def add_payout(self, code: str, toman: int) -> bool:
        """Record money the owner has already transferred by hand; never more than what is due."""
        with self._lock:
            if not self.shop(code) or not 0 < toman <= self.shop_report(code)["due"]:
                return False
            with self._tx() as c:
                c.execute("INSERT INTO payouts(code, toman, created_at) VALUES(?,?,?)", (code, toman, time.time()))
            return True

    def _sponsor(self, c, user_id: int) -> str | None:
        """The shop that pays for this user's next try-on, if its plan is live and the user is under the cap."""
        shop = c.execute("SELECT s.code, s.expires_at FROM users u JOIN shops s ON s.code=u.ref "
                         "WHERE u.id=? AND s.quota>0 AND s.expires_at>?", (user_id, time.time())).fetchone()
        if not shop:
            return None
        used = c.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND shop=? AND created_at>? "
                         "AND status IN ('running','done')",
                         (user_id, shop["code"], shop["expires_at"] - PLAN_SECONDS)).fetchone()[0]
        return shop["code"] if used < self._shop_user_limit else None

    def sponsored(self, user_id: int) -> bool:
        with self._lock:
            return self._sponsor(self._conn, self._wallet(self._conn, user_id)) is not None
