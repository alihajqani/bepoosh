"""Shops: arriving through a shop's link, and the shop owner's page with monthly plans."""
from __future__ import annotations

import math
import re
import time

from .. import texts
from .menu import button
from .payments import Payments

CODE = re.compile(r"^[a-z0-9_]{3,20}$")


class Shops(Payments):
    def arrive(self, user_id: int, code: str, typed: bool = False) -> None:
        """A shop link or a typed /code. Only a typed code gets an answer when it does nothing."""
        code = code.lower()
        if code.startswith("claim-"):
            shop = self.db.claim_shop(code[6:], user_id)
            self.api.send(user_id, texts.claimed(shop["name"]) if shop else texts.CLAIM_USED)
        elif CODE.match(code) and (self.db.refer(user_id, code) or typed and self.db.user(user_id)["ref"] == code):
            shop = self.db.shop(code)
            self.api.send(user_id, texts.arrived(shop["name"], self.db.sponsored(user_id)))
        elif typed:
            self.api.send(user_id, texts.CODE_NOT_NEW if self.db.shop(code) else texts.CODE_UNKNOWN)

    def show_shop(self, user_id: int) -> None:
        shops = self.db.shops(user_id)
        if not shops:
            return self.api.send(user_id, texts.NO_SHOP)
        for shop in shops:
            days = max(0, math.ceil((shop["expires_at"] - time.time()) / 86400))
            text = texts.shop_panel(
                shop["name"], self.hub.links(shop["code"]),
                self.db.shop_report(shop["code"]), shop["quota"], days, self.cfg.commission_percent,
                self.cfg.commission_days, self.cfg.payout_min)
            if self.cfg.wallet_token:
                rows = [[button(texts.plan_label(tries, toman), f"plan:{i}:{shop['code']}")]
                        for i, (tries, toman) in enumerate(self.cfg.shop_plans)]
            else:
                rows = self.pay_elsewhere(texts.BTN_PLAN_BALE)
            self.api.send(user_id, text, rows)

    def send_plan_invoice(self, user_id: int, data: str) -> None:
        _, index, code = (data.split(":", 2) + ["", ""])[:3]
        shop = self.db.shop(code)
        if (not self.cfg.wallet_token or not shop or shop["owner_id"] != self.db.user(user_id)["id"]
                or not index.isdigit() or int(index) >= len(self.cfg.shop_plans)):
            return
        tries, toman = self.cfg.shop_plans[int(index)]
        payload, rial = self.db.new_order(user_id, toman, code, tries)
        self.ask_payment(user_id, texts.PLAN_TITLE, texts.plan_description(tries, shop["name"]), payload, rial)
