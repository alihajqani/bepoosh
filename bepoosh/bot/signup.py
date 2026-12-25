"""Becoming a user: accept the terms, then prove a phone number, which opens its wallet."""
from __future__ import annotations

import re
import unicodedata

from .. import texts
from ..accounts import raw_id
from .menu import SUPPORT, Menu
from .payments import Payments

IRAN_MOBILE = re.compile(r"^989[0-9]{9}$")


def iran_mobile(raw: str) -> str | None:
    """Normalise +98 912..., 0912... or 912... to 98912...; None if it is not an Iranian mobile number."""
    digits = "".join(str(unicodedata.digit(ch)) for ch in raw or "" if ch.isdigit())  # also ۰۱۲ and ٠١٢
    if digits.startswith("0098"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "98" + digits[1:]
    elif len(digits) == 10:
        digits = "98" + digits
    return digits if IRAN_MOBILE.match(digits) else None


class Signup(Menu, Payments):
    def ask_phone(self, user_id: int, text: str = texts.ASK_PHONE) -> None:
        self.api.send(user_id, text, markup=self.bottom_keyboard(
            [[{"text": texts.BTN_PHONE, "request_contact": True}], [{"text": texts.M_SUPPORT}]]))

    def on_contact(self, user_id: int, contact: dict, forwarded: bool = False) -> None:
        """The number opens a wallet, so it must be proven: the messenger itself names the sender as its owner.

        A typed contact card has another owner or none, and a forwarded one may be a number the sender gave up.
        """
        phone, owner = iran_mobile(str(contact.get("phone_number", ""))), contact.get("user_id")
        if owner is None:
            self.alert(f"contact:{self.platform}", f"{self.platform} sent a contact without user_id, so it was "
                                                   "refused. If this happens to people who press the button, "
                                                   "nobody can register")
        if not phone or forwarded or owner != raw_id(user_id):
            return self.ask_phone(user_id, texts.PHONE_BAD)
        own_wallet = self.db.user(user_id)["id"]
        shops = self.db.waiting_shops(phone)
        granted = self.db.verify_phone(user_id, phone)
        user = self.db.user(user_id)
        if user["blocked"]:
            return self.api.send(user_id, texts.BLOCKED, [SUPPORT])
        if user["id"] == own_wallet:
            self.api.send(user_id, texts.phone_ok(granted), markup=self.keyboard(user_id))
            self.tell_shops(user_id, shops)
            return None if granted else self.show_wallet(user_id)
        self.api.send(user_id, texts.wallet_joined(user["free"], user["balance"], self.cfg.price_toman),
                      markup=self.keyboard(user_id))
        self.tell_shops(user_id, shops)
        for other in self.db.accounts(user_id):
            if other != user_id:
                self.tell(other, texts.account_joined(user_id))
        self.maybe_offer_buy(user_id)

    def tell_shops(self, user_id: int, shops: list) -> None:
        for shop in shops:
            self._safe_send(user_id, texts.shop_yours(shop["name"]))
