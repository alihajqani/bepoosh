"""Orders and the payments that fill a wallet or a shop's plan. A payment is counted once, by its charge id."""
from __future__ import annotations

import secrets
import sqlite3
import time

from .base import PLAN_SECONDS
from .wallets import Wallets


class Payments(Wallets):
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
