"""The hourly check of every wallet, and the admin's numbers."""
from __future__ import annotations

import sqlite3
import time

from .base import Base, day_start


class Reports(Base):
    def unbalanced(self) -> list[int]:
        """Users whose balance is not exactly top-ups + grants - charges of running and delivered jobs."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM (SELECT id, balance AS left_over FROM users "
                "UNION ALL SELECT p.user_id, -p.toman FROM payments p JOIN orders o USING(payload) "
                "WHERE o.shop IS NULL UNION ALL SELECT user_id, -toman FROM grants "
                "UNION ALL SELECT user_id, charged FROM jobs WHERE status IN ('running','done')) "
                "GROUP BY id HAVING SUM(left_over)<>0").fetchall()
        return [row["id"] for row in rows]

    def last_job(self, account: int) -> sqlite3.Row | None:
        with self._lock:
            return self._one("SELECT status, reason, created_at FROM jobs WHERE user_id=? ORDER BY id DESC LIMIT 1",
                             self._wallet(self._conn, account))

    def last_payment(self, account: int) -> sqlite3.Row | None:
        with self._lock:
            return self._one("SELECT toman, created_at FROM payments WHERE user_id=? ORDER BY created_at DESC LIMIT 1",
                             self._wallet(self._conn, account))

    def add_look_cost(self, toman: int) -> None:
        """The first look at a photo of a person is paid before there is a job to put its cost on."""
        with self._tx() as c:
            c.execute("INSERT INTO meta VALUES('looks_toman', ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = value + excluded.value", (toman,))

    def add_look(self, account: int, result: str) -> None:
        """What the first look at a photo of a person said: "ok", why it was refused, or "error" (our failure)."""
        with self._tx() as c:
            c.execute("INSERT INTO looks(account, result, created_at) VALUES(?,?,?)", (account, result, time.time()))

    def stats(self) -> dict[str, int]:
        one = lambda sql, *a: self._one(sql, *a)[0] or 0  # noqa: E731
        since = day_start()
        return {
            "users": one("SELECT COUNT(*) FROM users"),
            "bale_accounts": one("SELECT COUNT(*) FROM accounts WHERE id>0"),
            "telegram_accounts": one("SELECT COUNT(*) FROM accounts WHERE id<0"),
            "with_phone": one("SELECT COUNT(*) FROM users WHERE phone IS NOT NULL"),
            "buyers": one("SELECT COUNT(DISTINCT user_id) FROM payments WHERE toman>0"),
            "done": one("SELECT COUNT(*) FROM jobs WHERE status='done'"),
            "done_today": one("SELECT COUNT(*) FROM jobs WHERE status='done' AND created_at>?", since),
            "rejected_today": one("SELECT COUNT(*) FROM jobs WHERE status='rejected' AND created_at>?", since),
            "failed_today": one("SELECT COUNT(*) FROM jobs WHERE status='failed' AND created_at>?", since),
            "looks_refused_today": one("SELECT COUNT(*) FROM looks WHERE result NOT IN ('ok','error') "
                                       "AND created_at>?", since),
            "liked": one("SELECT COUNT(*) FROM jobs WHERE liked=1"),
            "disliked": one("SELECT COUNT(*) FROM jobs WHERE liked=0"),
            "topups_toman": one("SELECT SUM(p.toman) FROM payments p JOIN orders o USING(payload) "
                                "WHERE p.toman>0 AND o.shop IS NULL"),
            "plans_toman": one("SELECT SUM(p.toman) FROM payments p JOIN orders o USING(payload) "
                               "WHERE p.toman>0 AND o.shop IS NOT NULL"),
            "commission_due_toman": one("SELECT SUM(commission) FROM payments")
                                   + one("SELECT SUM(commission) FROM jobs") - one("SELECT SUM(toman) FROM payouts"),
            "wallets_toman": one("SELECT SUM(balance) FROM users"),
            "earned_toman": one("SELECT SUM(charged) FROM jobs WHERE status='done'"),
            "provider_cost_toman": one("SELECT SUM(cost_toman) FROM jobs")
                                   + one("SELECT SUM(value) FROM meta WHERE key='looks_toman'"),
        }
