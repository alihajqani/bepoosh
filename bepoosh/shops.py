"""Shops: referral links with commission, and monthly plans that pay for their customers' try-ons."""
from __future__ import annotations

import math
import re
import time

from . import texts

CODE = re.compile(r"^[a-z0-9_]{3,20}$")


class ShopCommands:
    """Mixed into Bot; uses self.cfg, self.db, self.bale, self.hub and self.account."""

    def arrive(self, user_id: int, code: str, typed: bool = False) -> None:
        """A shop link or a typed /code. Only a typed code gets an answer when it does nothing."""
        code = code.lower()
        if code.startswith("claim-"):
            shop = self.db.claim_shop(code[6:], user_id)
            self.bale.send(user_id, texts.claimed(shop["name"]) if shop else texts.CLAIM_USED)
        elif CODE.match(code) and (self.db.refer(user_id, code) or typed and self.db.user(user_id)["ref"] == code):
            shop = self.db.shop(code)
            self.bale.send(user_id, texts.arrived(shop["name"], self.db.sponsored(user_id)))
        elif typed:
            self.bale.send(user_id, texts.CODE_NOT_NEW if self.db.shop(code) else texts.CODE_UNKNOWN)

    def admin_command(self, user_id: int, command: str, args: list[str]) -> bool:
        """/newshop CODE OWNER_ID NAME, /shops, /payout CODE TOMAN. Returns True if it was one of these."""
        if command == "/newshop":
            if len(args) < 3 or not CODE.match(args[0].lower()) or not args[1].isdigit():
                reply = "/newshop CODE OWNER_ID NAME\nCODE: a-z 0-9 _ (3 to 20)"
            elif self.db.add_shop(args[0].lower(), self.account(int(args[1])), " ".join(args[2:])[:40]):
                reply = f"ok\n{self.hub.links(args[0].lower())}"
            else:
                reply = "this code is taken"
        elif command == "/shops":
            lines = []
            for shop in self.db.shops():
                r = self.db.shop_report(shop["code"])
                lines.append(f"{shop['code']}: users {r['users']}, due {r['due']}, quota {shop['quota']}")
            reply = "\n".join(lines) or "no shops yet"
        elif command == "/payout":
            ok = len(args) == 2 and args[1].isdigit() and self.db.add_payout(args[0].lower(), int(args[1]))
            reply = "recorded" if ok else "/payout CODE TOMAN (not more than what is due)"
        else:
            return False
        self.bale.send(user_id, reply)
        return True

    def show_shop(self, user_id: int) -> None:
        shops = self.db.shops(user_id)
        if not shops:
            return self.bale.send(user_id, texts.NO_SHOP)
        for shop in shops:
            days = max(0, math.ceil((shop["expires_at"] - time.time()) / 86400))
            text = texts.shop_panel(
                shop["name"], self.hub.links(shop["code"]),
                self.db.shop_report(shop["code"]), shop["quota"], days, self.cfg.commission_percent,
                self.cfg.commission_days, self.cfg.payout_min)
            rows = [[{"text": texts.plan_label(tries, toman), "callback_data": f"plan:{i}:{shop['code']}"}]
                    for i, (tries, toman) in enumerate(self.cfg.shop_plans)] if self.cfg.wallet_token else self.pay_elsewhere(texts.BTN_PLAN_BALE)
            self.bale.send(user_id, text, rows)

    def send_plan_invoice(self, user_id: int, data: str) -> None:
        _, index, code = (data.split(":", 2) + ["", ""])[:3]
        shop = self.db.shop(code)
        if (not self.cfg.wallet_token or not shop or shop["owner_id"] != self.db.user(user_id)["id"]
                or not index.isdigit() or int(index) >= len(self.cfg.shop_plans)):
            return
        tries, toman = self.cfg.shop_plans[int(index)]
        payload, rial = self.db.new_order(user_id, toman, code, tries)
        self.bale.call("sendInvoice", chat_id=user_id, title=texts.PLAN_TITLE,
                       description=texts.plan_description(tries, shop["name"]), payload=payload,
                       provider_token=self.cfg.wallet_token,
                       prices=[{"label": texts.PLAN_TITLE, "amount": rial}])

    def plan_paid(self, user_id: int, order) -> None:
        self.bale.send(user_id, texts.plan_paid(order["tries"]))
