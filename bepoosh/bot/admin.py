"""Owner's panel inside the bot: numbers, shops, and support actions on one user. Only ADMIN_ID gets in."""
from __future__ import annotations

import re
import secrets

from .. import texts
from ..accounts import BALE
from .base import Base
from .menu import button
from .shops import CODE


def forward_source(msg: dict) -> tuple[dict, dict, bool]:
    """(sender, chat, is it a forward). Telegram puts all of it in `forward_origin`, Bale in `forward_*` fields."""
    origin = msg.get("forward_origin") or {}
    sender = msg.get("forward_from") or origin.get("sender_user") or {}
    chat = msg.get("forward_from_chat") or origin.get("chat") or origin.get("sender_chat") or {}
    return sender, chat, any(k in msg for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date"))


def parse_shop(args: list[str]) -> tuple[str, int, str] | None:
    """(code, owner's plain id, name) from "CODE OWNER_ID NAME", or None if it is not that."""
    if len(args) < 3 or not CODE.match(args[0].lower()) or not args[1].isdecimal():
        return None
    return args[0].lower(), int(args[1]), " ".join(args[2:])[:40]


class AdminPanel(Base):
    """The panel's buttons, and the same work as typed commands. The caller lets only the admin in."""

    def show_panel(self, admin: int) -> None:
        self.api.send(admin, texts.ADMIN_TITLE, [
            [button(texts.A_STATS, "adm:stats"), button(texts.A_SHOPS, "adm:shops")],
            [button(texts.A_USER, "adm:find"), button(texts.A_NEWSHOP, "adm:newshop")]])

    def shop_from_message(self, admin: int, msg: dict) -> bool:
        """While a new shop is awaited, a forwarded message (or contact card) of the seller is enough."""
        contact = msg.get("contact") or {}
        sender, chat, forwarded = forward_source(msg)
        if self._pending.get(admin) != "newshop" or not (forwarded or contact):
            return False
        if chat.get("id") and not sender:
            self._pending.pop(admin, None)
            self.shop_for_channel(admin, chat)
            return True
        if contact.get("user_id"):
            sender = {**contact, "id": contact["user_id"]}
        if not sender.get("id") or sender.get("is_bot"):
            self.api.send(admin, texts.A_NO_SENDER)  # still waiting: forward another one or type it
            return True
        self._pending.pop(admin, None)
        owner = self.account(sender["id"])
        owned = self.db.shops(owner)
        if owned:
            code = owned[0]["code"]
            self.api.send(admin, texts.shop_exists(owned[0]["name"], self.hub.links(code)))
            return True
        code = self.free_code()
        name = " ".join(filter(None, (sender.get("first_name"), sender.get("last_name")))).strip()
        name = (name or sender.get("username") or code)[:40]
        self.db.add_shop(code, owner, name)
        self.api.send(admin, texts.shop_made(name, self.hub.links(code)))
        return True

    def shop_for_channel(self, admin: int, chat: dict) -> None:
        channel = chat["id"] if self.platform == BALE else f"{self.platform}:{chat['id']}"
        shop = self.db.channel_shop(channel)
        if not shop:
            username = (chat.get("username") or "").lower()
            code = username if CODE.match(username) and not self.db.shop(username) else self.free_code()
            self.db.add_channel_shop(code, channel, (chat.get("title") or code)[:40], secrets.token_hex(8))
            shop = self.db.shop(code)
        self.api.send(admin, texts.shop_made(shop["name"], self.hub.links(shop["code"])))
        if shop["claim"]:
            self.send_claim(admin, shop)

    def send_claim(self, admin: int, shop) -> None:
        self.api.send(admin, texts.claim_note(self.hub.links(f"claim-{shop['claim']}"), shop["claim"]))

    def free_code(self) -> str:
        number = 1
        while self.db.shop(f"shop{number}"):
            number += 1
        return f"shop{number}"

    def admin_input(self, admin: int, text: str) -> bool:
        """The message answering a panel question. Returns True if one was waiting."""
        waiting = self._pending.pop(admin, None)
        if waiting == "find":
            user = self.db.find_user(text, self.platform)
            self.show_user(admin, user["id"]) if user else self.api.send(admin, texts.A_NOT_FOUND)
        elif waiting == "newshop":
            shop = parse_shop(text.split())
            if not shop:
                self._pending[admin] = "newshop"
                self.api.send(admin, texts.A_ASK_SHOP)
            elif self.db.add_shop(shop[0], self.account(shop[1]), shop[2]):
                self.api.send(admin, texts.shop_made(shop[2], self.hub.links(shop[0])))
            else:
                self.api.send(admin, texts.A_CODE_TAKEN)
        return waiting is not None

    def admin_command(self, user_id: int, command: str, args: list[str]) -> bool:
        """/newshop CODE OWNER_ID NAME, /shops, /payout CODE TOMAN. Returns True if it was one of these."""
        if command == "/newshop":
            shop = parse_shop(args)
            if not shop:
                reply = "/newshop CODE OWNER_ID NAME\nCODE: a-z 0-9 _ (3 to 20)"
            elif self.db.add_shop(shop[0], self.account(shop[1]), shop[2]):
                reply = f"ok\n{self.hub.links(shop[0])}"
            else:
                reply = "this code is taken"
        elif command == "/shops":
            lines = []
            for shop in self.db.shops():
                r = self.db.shop_report(shop["code"])
                lines.append(f"{shop['code']}: users {r['users']}, due {r['due']}, quota {shop['quota']}")
            reply = "\n".join(lines) or "no shops yet"
        elif command == "/payout":
            ok = len(args) == 2 and args[1].isdecimal() and self.db.add_payout(args[0].lower(), int(args[1]))
            reply = "recorded" if ok else "/payout CODE TOMAN (not more than what is due)"
        else:
            return False
        self.api.send(user_id, reply)
        return True

    def show_user(self, admin: int, user_id: int) -> None:
        user = self.db.wallet(user_id)
        if not user:
            return self.api.send(admin, texts.A_NOT_FOUND)
        block = (button(texts.A_UNBLOCK, f"adm:unblock:{user_id}") if user["blocked"]
                 else button(texts.A_BLOCK, f"adm:block:{user_id}"))
        self.api.send(admin, texts.user_card(user, self.db.done_count(user_id), self.db.accounts(user_id)), [
            [button(texts.A_GIFT_FREE, f"adm:free:{user_id}"),
             button(texts.gift_money(self.cfg.price_toman), f"adm:money:{user_id}")],
            [block]])

    def admin_button(self, admin: int, data: str) -> None:
        if not self.is_admin(admin):
            return
        self._pending.pop(admin, None)
        _, action, arg = (data.split(":", 2) + ["", ""])[:3]
        if action == "stats":
            self.api.send(admin, texts.stats(self.db.stats()))
        elif action == "shops":
            self.show_shops(admin)
        elif action in ("find", "newshop"):
            self._pending[admin] = action
            self.api.send(admin, texts.A_ASK_USER if action == "find" else texts.A_ASK_SHOP)
        elif action in ("free", "money", "block", "unblock") and re.fullmatch(r"-?[0-9]+", arg):
            user_id = int(arg)
            if action == "free":
                self.db.grant(user_id, free=1)
            elif action == "money":
                self.db.grant(user_id, toman=self.cfg.price_toman)
            else:
                self.db.set_blocked(user_id, action == "block")
            self.show_user(admin, user_id)
        elif action == "pay" and self.db.shop(arg):
            # Ask first, and carry the amount so a later tap cannot record a different sum.
            due = self.db.shop_report(arg)["due"]
            if due > 0:
                self.api.send(admin, texts.confirm_payout(arg, due),
                              [[button(texts.A_CONFIRM, f"adm:paid:{arg}:{due}")]])
        elif action == "paid":
            code, _, amount = arg.partition(":")
            ok = amount.isdecimal() and self.db.add_payout(code, int(amount))
            self.api.send(admin, texts.A_PAYOUT_OK if ok else texts.A_PAYOUT_NO)

    def show_shops(self, admin: int) -> None:
        shops = self.db.shops()
        if not shops:
            return self.api.send(admin, texts.A_NO_SHOPS)
        for shop in shops:
            report = self.db.shop_report(shop["code"])
            rows = [[button(texts.A_PAY, f"adm:pay:{shop['code']}")]] if report["due"] > 0 else None
            self.api.send(admin, texts.shop_line(shop, report), rows)
            if shop["claim"]:
                self.send_claim(admin, shop)
