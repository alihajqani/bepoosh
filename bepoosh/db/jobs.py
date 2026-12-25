"""Try-on jobs: the charge is reserved when a job opens, and given back unless it ends as "done"."""
from __future__ import annotations

import sqlite3
import time

from .base import day_start
from .shops import Shops


class Jobs(Shops):
    def reserve(self, user_id: int, daily_free_limit: int, daily_attempts: int,
                price: int) -> tuple[int | None, str]:
        """Take one free try, or `price` toman from the wallet, and open a job.

        Returns (job id, "") or (None, reason).
        """
        since, account = day_start(), user_id
        with self._tx() as c:
            user_id = self._wallet(c, account)
            user = c.execute("SELECT free, balance FROM users WHERE id=?", (user_id,)).fetchone()
            count = lambda where, *a: c.execute(  # noqa: E731
                f"SELECT COUNT(*) FROM jobs WHERE {where}", a).fetchone()[0]
            if count("user_id=? AND status='running'", user_id):
                return None, "busy"
            if count("user_id=? AND created_at>?", user_id, since) >= daily_attempts:
                return None, "too_many"
            shop = self._sponsor(c, user_id)
            if shop:
                c.execute("UPDATE shops SET quota=quota-1 WHERE code=?", (shop,))
                job = c.execute("INSERT INTO jobs(user_id, kind, status, created_at, shop, account) "
                                "VALUES(?,'shop','running',?,?,?)", (user_id, time.time(), shop, account))
                return job.lastrowid, ""
            if not user or (user["free"] == 0 and user["balance"] < price):
                return None, "no_credit"
            free_left = daily_free_limit > count(
                "kind='free' AND status IN ('running','done') AND created_at>?", since)
            if user["free"] and free_left:
                kind, charged = "free", 0
                c.execute("UPDATE users SET free=free-1 WHERE id=?", (user_id,))
            elif user["balance"] >= price:
                kind, charged = "paid", price
                c.execute("UPDATE users SET balance=balance-? WHERE id=?", (price, user_id))
            else:
                return None, "free_full"
            job = c.execute("INSERT INTO jobs(user_id, kind, status, created_at, charged, account) "
                            "VALUES(?,?,'running',?,?,?)", (user_id, kind, time.time(), charged, account))
            return job.lastrowid, ""

    def finish(self, job_id: int, status: str, reason: str = "",
               cost_usd: float = 0.0, cost_toman: int = 0) -> bool:
        """Close a job once and record what the provider charged us. Anything except "done" refunds."""
        with self._tx() as c:
            job = c.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job:
                return False
            c.execute("UPDATE jobs SET status=?, reason=?, finished_at=?, cost_usd=?, cost_toman=? WHERE id=?",
                      (status, reason, time.time(), cost_usd, cost_toman, job_id))
            if status != "done":
                if job["kind"] == "shop":
                    c.execute("UPDATE shops SET quota=quota+1 WHERE code=?", (job["shop"],))
                elif job["kind"] == "free":
                    c.execute("UPDATE users SET free=free+1 WHERE id=?", (job["user_id"],))
                else:
                    c.execute("UPDATE users SET balance=balance+? WHERE id=?", (job["charged"], job["user_id"]))
            return True

    def rate(self, job_id: int, account: int, liked: bool) -> bool:
        """What the customer thinks of a delivered picture; the last answer counts. False if it is not theirs."""
        with self._tx() as c:
            return bool(c.execute("UPDATE jobs SET liked=? WHERE id=? AND account=? AND status='done'",
                                  (int(liked), job_id, account)).rowcount)

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM jobs WHERE id=?", job_id)

    def running(self) -> int:
        return self._one("SELECT COUNT(*) FROM jobs WHERE status='running'")[0]

    def done_count(self, user_id: int) -> int:
        return self._one("SELECT COUNT(*) FROM jobs WHERE status='done' AND user_id="
                         "COALESCE((SELECT user_id FROM accounts WHERE id=?1), ?1)", user_id)[0]

    def recover(self) -> list[int]:
        """After a crash: refund jobs that never finished. Returns the accounts to tell."""
        with self._lock:
            rows = self._conn.execute("SELECT id, COALESCE(account, user_id) AS account FROM jobs "
                                      "WHERE status='running'").fetchall()
        for row in rows:
            self.finish(row["id"], "failed", "restart")
        return [row["account"] for row in rows]
