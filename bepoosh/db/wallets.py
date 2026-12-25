"""Accounts and the wallets behind them: terms, phone, last photo, and the admin's support actions."""
from __future__ import annotations

import sqlite3
import time

from ..accounts import BALE, account_id
from .base import PERSON_TTL, Base


class Wallets(Base):
    def user(self, account: int) -> sqlite3.Row:
        """The account and its wallet in one row (`id` is the wallet), created on first sight."""
        with self._tx() as c:
            now = time.time()
            if c.execute("INSERT OR IGNORE INTO accounts(id, user_id, created_at) VALUES(?,?,?)",
                         (account, account, now)).rowcount:
                c.execute("INSERT INTO users(id, created_at) VALUES(?,?)", (account, now))
            self._forget_expired(c)
            return c.execute(
                "SELECT a.consent_at, a.person_file, a.person_at, a.person_check, u.id, u.created_at, u.phone, "
                "u.phone_at, u.free, u.balance, u.ref, u.ref_at, u.blocked "
                "FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.id=?",
                (account,)).fetchone()

    def accounts(self, account: int) -> list[int]:
        """Every account that uses the same wallet, oldest first."""
        with self._lock:
            return [row["id"] for row in self._conn.execute(
                "SELECT id FROM accounts WHERE user_id=? ORDER BY created_at", (self._wallet(self._conn, account),))]

    def accept_terms(self, user_id: int) -> None:
        with self._tx() as c:
            c.execute("UPDATE accounts SET consent_at=? WHERE id=?", (time.time(), user_id))

    def verify_phone(self, user_id: int, phone: str) -> int:
        """Join the wallet of this number, or make the account's own wallet the one of a new number.

        The caller must have proof that the number is the account's own: it opens the money kept there.
        Returns the free tries granted, which a number gets once.
        """
        with self._tx() as c:
            mine = c.execute("SELECT id, phone FROM users WHERE id=?", (self._wallet(c, user_id),)).fetchone()
            if not mine or mine["phone"]:
                return 0  # a phone is set once per account
            seen = c.execute("SELECT user_id FROM phones WHERE phone=?", (phone,)).fetchone()
            if seen:
                self._merge(c, mine["id"], seen["user_id"])
                self._own_shops(c, seen["user_id"], phone)
                return 0
            c.execute("INSERT INTO phones VALUES(?,?,?)", (phone, mine["id"], time.time()))
            c.execute("UPDATE users SET phone=?, phone_at=?, free=free+? WHERE id=?",
                      (phone, time.time(), self._free_trials, mine["id"]))
            self._own_shops(c, mine["id"], phone)
            return self._free_trials

    def _merge(self, c, source: int, target: int) -> None:
        """Move all of a wallet without a phone into another. Its referral is dropped: the person is not new."""
        old = c.execute("SELECT free, balance, blocked FROM users WHERE id=?", (source,)).fetchone()
        for table, column in (("accounts", "user_id"), ("jobs", "user_id"), ("orders", "user_id"),
                              ("payments", "user_id"), ("grants", "user_id"), ("shops", "owner_id")):
            c.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (target, source))
        c.execute("UPDATE users SET free=free+?, balance=balance+?, blocked=MAX(blocked,?) WHERE id=?",
                  (old["free"], old["balance"], old["blocked"], target))
        c.execute("DELETE FROM users WHERE id=?", (source,))
        self._drop_own_referral(c, target)

    def _own_shops(self, c, owner: int, phone: str) -> None:
        """Hand over the shops that were made for this number, now that it is proven."""
        c.execute("UPDATE shops SET owner_id=? WHERE owner_phone=? AND owner_id=0", (owner, phone))
        self._drop_own_referral(c, owner)

    @staticmethod
    def _drop_own_referral(c, owner: int) -> None:
        """A shop earns nothing from its owner's own top-ups."""
        c.execute("UPDATE users SET ref=NULL, ref_at=NULL WHERE id=? AND ref IN "
                  "(SELECT code FROM shops WHERE owner_id=?)", (owner, owner))

    def set_person(self, user_id: int, file_id: str | None) -> None:
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_file=?, person_at=?, person_check=NULL WHERE id=?",
                      (file_id, time.time() if file_id else None, user_id))

    def keep_check(self, user_id: int, file_id: str, check: str) -> None:
        """Remember what the first look saw, unless the photo has changed since."""
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_check=? WHERE id=? AND person_file=?", (check, user_id, file_id))

    def cut_off_looks(self) -> list[int]:
        """Accounts whose photo is still here and who may be waiting to hear about it, after a stop."""
        with self._lock:
            return [row["id"] for row in self._conn.execute(
                "SELECT id FROM accounts WHERE person_check IS NULL AND person_file IS NOT NULL AND person_at > ?",
                (time.time() - PERSON_TTL,))]

    def forget_person(self, user_id: int, file_id: str) -> None:
        """Drop this photo only: the user may have sent a newer one while its job was running."""
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_file=NULL, person_at=NULL, person_check=NULL "
                      "WHERE id=? AND person_file=?", (user_id, file_id))

    def forget_old_photos(self) -> None:
        with self._tx() as c:
            self._forget_expired(c)

    @staticmethod
    def _forget_expired(c) -> None:
        """`person_at` stays: a time without a photo means that the photo ran out, not that the customer removed it."""
        c.execute("UPDATE accounts SET person_file=NULL, person_check=NULL WHERE person_file IS NOT NULL "
                  "AND person_at < ?", (time.time() - PERSON_TTL,))

    # support actions from the admin panel
    def wallet(self, account: int) -> sqlite3.Row | None:
        """The wallet of an account, without creating anything."""
        with self._lock:
            return self._one("SELECT * FROM users WHERE id=?", self._wallet(self._conn, account))

    def find_user(self, query: str, platform: str = BALE) -> sqlite3.Row | None:
        """By phone number, or by id on the messenger the admin is using; never creates a user."""
        digits = "".join(str(int(ch)) for ch in query if ch.isdecimal())
        if not digits or len(digits) > 15:
            return None
        phone = "98" + digits[-10:] if len(digits) >= 10 else ""
        by_phone = self._one("SELECT u.* FROM users u JOIN phones p ON p.user_id=u.id WHERE p.phone=?", phone)
        by_id = self.wallet(account_id(platform, int(digits)))
        # 0912... and 98912... are written like a phone; the same digits may also be somebody's id.
        return by_phone or by_id if digits[0] == "0" or len(digits) >= 12 else by_id or by_phone

    def grant(self, user_id: int, free: int = 0, toman: int = 0) -> None:
        with self._tx() as c:
            user_id = self._wallet(c, user_id)
            if c.execute("UPDATE users SET free=free+?, balance=balance+? WHERE id=?",
                         (free, toman, user_id)).rowcount:
                c.execute("INSERT INTO grants(user_id, free, toman, created_at) VALUES(?,?,?,?)",
                          (user_id, free, toman, time.time()))

    def set_blocked(self, user_id: int, blocked: bool) -> None:
        with self._tx() as c:
            c.execute("UPDATE users SET blocked=? WHERE id=?", (int(blocked), self._wallet(c, user_id)))
