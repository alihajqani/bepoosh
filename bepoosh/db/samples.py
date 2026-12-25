"""Photos of a delivered try-on that the team may look at, if the customer agrees.

Only file ids: for 10 minutes while we wait for the permission, for one day with it."""
from __future__ import annotations

import sqlite3
import time

from .base import DAY, PERSON_TTL, Base, day_start

SHOWN_FOR = 23 * 3600  # housekeeping runs every hour, so a photo is gone within the day we promise
RETRY_AFTER = 600  # an older one that was not shown is not being sent right now


class Samples(Base):
    def keep_sample(self, job_id: int, account: int, person: str, garment: str, result: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR IGNORE INTO samples(job_id, account, person_file, garment_file, result_file, "
                      "created_at) VALUES(?,?,?,?,?,?)", (job_id, account, person, garment, result, time.time()))

    def sample(self, job_id: int, account: int) -> sqlite3.Row | None:
        now = time.time()
        return self._one("SELECT * FROM samples WHERE job_id=? AND account=? "
                         "AND created_at > CASE WHEN agreed_at IS NULL THEN ? ELSE ? END",
                         job_id, account, now - PERSON_TTL, now - DAY)

    def reward_due(self, job_id: int) -> bool:
        """Only a try-on paid from the wallet, and only once per wallet per day."""
        return bool(self._one(
            "SELECT 1 FROM jobs j WHERE j.id=? AND j.kind='paid' AND NOT EXISTS(SELECT 1 FROM grants g "
            "WHERE g.user_id=j.user_id AND g.job IS NOT NULL AND g.created_at>=?)", job_id, day_start()))

    def agree(self, job_id: int, account: int, reward: int, promised: bool) -> tuple[str, int]:
        """Record the permission and pay the reward, once. Returns (outcome, toman added).

        "ok", "again" (agreed before), "late" (nothing left to share), or "no_reward": money was promised
        but another try-on took today's reward. Then nothing changes, so the customer can decide again.
        """
        with self._tx() as c:
            sample = self.sample(job_id, account)
            if not sample:
                return "late", 0
            if sample["agreed_at"]:
                return "again", 0
            toman = reward if promised and self.reward_due(job_id) else 0
            if promised and not toman:
                return "no_reward", 0
            c.execute("UPDATE samples SET agreed_at=? WHERE job_id=?", (time.time(), job_id))
            if toman:
                wallet = self._wallet(c, account)
                c.execute("UPDATE users SET balance=balance+? WHERE id=?", (toman, wallet))
                c.execute("INSERT INTO grants(user_id, free, toman, created_at, job) VALUES(?,0,?,?,?)",
                          (wallet, toman, time.time(), job_id))
            return "ok", toman

    def samples_waiting(self) -> list[sqlite3.Row]:
        """Agreed, but the admin did not get them: the messenger was down or the bot stopped halfway."""
        with self._lock:
            return self._conn.execute("SELECT job_id, account FROM samples WHERE shown_at IS NULL AND agreed_at<?",
                                      (time.time() - RETRY_AFTER,)).fetchall()

    def sample_shown(self, job_id: int) -> None:
        with self._tx() as c:
            c.execute("UPDATE samples SET shown_at=? WHERE job_id=?", (time.time(), job_id))

    def forget_sample(self, job_id: int, account: int) -> bool:
        """The customer said no. True if they had agreed before: then what was shown is due for deletion now."""
        with self._tx() as c:
            agreed = c.execute("SELECT 1 FROM samples WHERE job_id=? AND account=? AND agreed_at IS NOT NULL",
                               (job_id, account)).fetchone()
            c.execute("DELETE FROM samples WHERE job_id=? AND account=?", (job_id, account))
            shown = c.execute("UPDATE shown SET delete_at=0 WHERE job_id=? AND account=?", (job_id, account))
            return bool(agreed or shown.rowcount)

    def forget_samples(self, account: int) -> None:
        """The customer takes everything back: what was shown is due for deletion now."""
        with self._tx() as c:
            c.execute("DELETE FROM samples WHERE account=?", (account,))
            c.execute("UPDATE shown SET delete_at=0 WHERE account=?", (account,))

    def forget_old_samples(self) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM samples WHERE created_at < CASE WHEN agreed_at IS NULL THEN ? ELSE ? END",
                      (time.time() - PERSON_TTL, time.time() - DAY))

    # messages with a customer's photo in the admin's chat
    def add_shown(self, chat: int, message_id: int, job_id: int, account: int) -> None:
        now = time.time()
        with self._tx() as c:
            kept = c.execute("SELECT 1 FROM samples WHERE job_id=?", (job_id,)).fetchone()
            c.execute("INSERT OR REPLACE INTO shown(chat, message_id, job_id, account, sent_at, delete_at) "
                      "VALUES(?,?,?,?,?,?)", (chat, message_id, job_id, account, now, now + SHOWN_FOR if kept else 0))

    def shown_too_long(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT * FROM shown WHERE delete_at<=?", (time.time(),)).fetchall()

    def drop_shown(self, chat: int, message_id: int) -> bool:
        with self._tx() as c:
            return bool(c.execute("DELETE FROM shown WHERE chat=? AND message_id=?", (chat, message_id)).rowcount)
