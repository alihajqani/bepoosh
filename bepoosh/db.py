"""SQLite storage: accounts, wallets (toman), jobs and payments. No photo is ever stored here.

An account is one person on one messenger (terms, last photo). A wallet (table `users`) is one phone number:
money, free tries, referral, block. An account starts with a wallet of its own, which is merged into the wallet
of its phone number when the phone is shared. Every method takes an account id and finds the wallet itself;
a wallet's id is the id of its first account, so it can be passed the same way.

Money is kept in toman as integers; Bale invoices use rial (x10), converted only at the edge."""
from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .accounts import BALE, account_id

log = logging.getLogger("bepoosh")
PERSON_TTL = 24 * 3600
DAY = 24 * 3600
PLAN_SECONDS = 30 * DAY
TEHRAN = 3.5 * 3600  # UTC+3:30 all year: Iran dropped daylight saving time in 2022


def day_start() -> float:
    """Last midnight in Tehran. The bot tells people "today" and "tomorrow", so limits follow their day."""
    now = time.time()
    return now - (now + TEHRAN) % DAY

# users.consent_at, person_file and person_at are from before Telegram: read once to fill `accounts`, then unused.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, created_at REAL NOT NULL, consent_at REAL,
  phone TEXT, phone_at REAL,
  person_file TEXT, person_at REAL,
  free INTEGER NOT NULL DEFAULT 0 CHECK(free >= 0),
  balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0));
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL,
  consent_at REAL, person_file TEXT, person_at REAL);
CREATE INDEX IF NOT EXISTS accounts_user ON accounts(user_id);
CREATE TABLE IF NOT EXISTS phones(
  phone TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT, created_at REAL NOT NULL, finished_at REAL,
  charged INTEGER NOT NULL DEFAULT 0,
  cost_toman INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user_id, created_at);
CREATE TABLE IF NOT EXISTS orders(
  payload TEXT PRIMARY KEY, user_id INTEGER NOT NULL, toman INTEGER NOT NULL,
  rial INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS payments(
  charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT NOT NULL,
  rial INTEGER NOT NULL, toman INTEGER NOT NULL, provider_id TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shops(
  code TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, name TEXT NOT NULL, created_at REAL NOT NULL,
  quota INTEGER NOT NULL DEFAULT 0 CHECK(quota >= 0), expires_at REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS payouts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, toman INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS grants(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, free INTEGER NOT NULL,
  toman INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


# Columns added after the first version; added to an existing database on start.
ADDED_COLUMNS = {
    "users": ("ref TEXT", "ref_at REAL", "blocked INTEGER NOT NULL DEFAULT 0"),
    "jobs": ("shop TEXT", "ref TEXT", "commission INTEGER NOT NULL DEFAULT 0",
             "account INTEGER"),
    "shops": ("channel INTEGER", "claim TEXT"),
    "orders": ("shop TEXT", "tries INTEGER NOT NULL DEFAULT 0"),
    "payments": ("ref TEXT", "commission INTEGER NOT NULL DEFAULT 0"),
}


class DB:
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
            c.execute("INSERT OR IGNORE INTO accounts SELECT id, id, created_at, consent_at, person_file, person_at "
                      "FROM users")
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

    # accounts and their wallets
    @staticmethod
    def _wallet(c, account: int) -> int:
        """The wallet this account uses. An account we have not met yet will start with one of its own id."""
        row = c.execute("SELECT user_id FROM accounts WHERE id=?", (account,)).fetchone()
        return row["user_id"] if row else account

    def user(self, account: int) -> sqlite3.Row:
        """The account and its wallet in one row (`id` is the wallet), created on first sight."""
        with self._tx() as c:
            now = time.time()
            if c.execute("INSERT OR IGNORE INTO accounts(id, user_id, created_at) VALUES(?,?,?)",
                         (account, account, now)).rowcount:
                c.execute("INSERT INTO users(id, created_at) VALUES(?,?)", (account, now))
            return c.execute(
                "SELECT a.consent_at, a.person_file, a.person_at, u.id, u.created_at, u.phone, u.phone_at, u.free, "
                "u.balance, u.ref, u.ref_at, u.blocked FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.id=?",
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
                return 0
            c.execute("INSERT INTO phones VALUES(?,?,?)", (phone, mine["id"], time.time()))
            c.execute("UPDATE users SET phone=?, phone_at=?, free=free+? WHERE id=?",
                      (phone, time.time(), self._free_trials, mine["id"]))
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

    @staticmethod
    def _drop_own_referral(c, owner: int) -> None:
        """A shop earns nothing from its owner's own top-ups."""
        c.execute("UPDATE users SET ref=NULL, ref_at=NULL WHERE id=? AND ref IN "
                  "(SELECT code FROM shops WHERE owner_id=?)", (owner, owner))

    def set_person(self, user_id: int, file_id: str | None) -> None:
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_file=?, person_at=? WHERE id=?",
                      (file_id, time.time() if file_id else None, user_id))

    def forget_person(self, user_id: int, file_id: str) -> None:
        """Drop this photo only: the user may have sent a newer one while its job was running."""
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_file=NULL, person_at=NULL WHERE id=? AND person_file=?",
                      (user_id, file_id))

    def forget_old_photos(self) -> None:
        with self._tx() as c:
            c.execute("UPDATE accounts SET person_file=NULL, person_at=NULL WHERE person_at < ?",
                      (time.time() - PERSON_TTL,))

    # jobs and wallet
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

    def job(self, job_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM jobs WHERE id=?", job_id)

    def running(self) -> int:
        return self._one("SELECT COUNT(*) FROM jobs WHERE status='running'")[0]

    def recover(self) -> list[int]:
        """After a crash: refund jobs that never finished. Returns the accounts to tell."""
        with self._lock:
            rows = self._conn.execute("SELECT id, COALESCE(account, user_id) AS account FROM jobs WHERE status='running'").fetchall()
        for row in rows:
            self.finish(row["id"], "failed", "restart")
        return [row["account"] for row in rows]

    # payments
    def new_order(self, user_id: int, toman: int, shop: str | None = None, tries: int = 0) -> tuple[str, int]:
        """Open a wallet top-up, or with `shop` a plan order. Returns (invoice payload, rial to charge)."""
        payload, rial = secrets.token_urlsafe(18), toman * 10
        with self._tx() as c:
            c.execute("INSERT INTO orders(payload, user_id, toman, rial, created_at, shop, tries) "
                      "VALUES(?,?,?,?,?,?,?)",
                      (payload, self._wallet(c, user_id), toman, rial, time.time(), shop, tries))
        return payload, rial

    def order(self, payload: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM orders WHERE payload=?", payload)

    def order_matches(self, payload: str, user_id: int, rial: int) -> bool:
        with self._lock:
            order = self.order(payload)
            return bool(order and order["user_id"] == self._wallet(self._conn, user_id) and order["rial"] == rial)

    def pay(self, charge_id: str, payload: str, user_id: int, rial: int, provider_id: str) -> int | None:
        """Record a payment once, then fill the wallet or, for a plan order, the shop's quota.

        Returns the toman added, None for a repeated update, 0 if it matches no order.
        """
        with self._tx() as c:
            user_id = self._wallet(c, user_id)
            if c.execute("SELECT 1 FROM payments WHERE charge_id=?", (charge_id,)).fetchone():
                return None
            order = c.execute("SELECT * FROM orders WHERE payload=?", (payload,)).fetchone()
            ok = order and order["user_id"] == user_id and order["rial"] == rial
            toman = order["toman"] if ok else 0
            c.execute("INSERT INTO payments(charge_id, user_id, payload, rial, toman, provider_id, created_at) "
                      "VALUES(?,?,?,?,?,?,?)",
                      (charge_id, user_id, payload, rial, toman, provider_id, time.time()))
            if toman and order["shop"]:
                now = time.time()
                # Buying while a plan is live adds to it; an expired leftover is dropped.
                c.execute("UPDATE shops SET quota=(CASE WHEN expires_at>? THEN quota ELSE 0 END)+?, "
                          "expires_at=? WHERE code=?", (now, order["tries"], now + PLAN_SECONDS, order["shop"]))
            elif toman:
                c.execute("UPDATE users SET balance=balance+? WHERE id=?", (toman, user_id))
                # The shop earns on the top-up itself, not on what is later spent.
                user = c.execute("SELECT ref, ref_at FROM users WHERE id=?", (user_id,)).fetchone()
                if user["ref"] and time.time() - user["ref_at"] < self._ref_seconds:
                    c.execute("UPDATE payments SET ref=?, commission=? WHERE charge_id=?",
                              (user["ref"], toman * self._percent // 100, charge_id))
            return toman

    # shops: referral commission and monthly plans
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

    def done_count(self, user_id: int) -> int:
        return self._one("SELECT COUNT(*) FROM jobs WHERE status='done' AND user_id="
                         "COALESCE((SELECT user_id FROM accounts WHERE id=?1), ?1)", user_id)[0]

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

    # bookkeeping
    def unbalanced(self) -> list[int]:
        """Users whose balance is not exactly top-ups + grants - charges of running and delivered jobs."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM (SELECT id, balance AS left_over FROM users "
                "UNION ALL SELECT p.user_id, -p.toman FROM payments p JOIN orders o USING(payload) WHERE o.shop IS NULL "
                "UNION ALL SELECT user_id, -toman FROM grants "
                "UNION ALL SELECT user_id, charged FROM jobs WHERE status IN ('running','done')) "
                "GROUP BY id HAVING SUM(left_over)<>0").fetchall()
        return [row["id"] for row in rows]

    @staticmethod
    def _offset_key(platform: str) -> str:
        return "offset" if platform == BALE else f"offset:{platform}"

    def offset(self, platform: str = BALE) -> int | None:
        row = self._one("SELECT value FROM meta WHERE key=?", self._offset_key(platform))
        return int(row["value"]) if row else None

    def set_offset(self, value: int, platform: str = BALE) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (self._offset_key(platform), str(value)))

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
            "topups_toman": one("SELECT SUM(p.toman) FROM payments p JOIN orders o USING(payload) "
                                "WHERE p.toman>0 AND o.shop IS NULL"),
            "plans_toman": one("SELECT SUM(p.toman) FROM payments p JOIN orders o USING(payload) "
                               "WHERE p.toman>0 AND o.shop IS NOT NULL"),
            "commission_due_toman": one("SELECT SUM(commission) FROM payments")
                                   + one("SELECT SUM(commission) FROM jobs") - one("SELECT SUM(toman) FROM payouts"),
            "wallets_toman": one("SELECT SUM(balance) FROM users"),
            "earned_toman": one("SELECT SUM(charged) FROM jobs WHERE status='done'"),
            "provider_cost_toman": one("SELECT SUM(cost_toman) FROM jobs"),
        }
