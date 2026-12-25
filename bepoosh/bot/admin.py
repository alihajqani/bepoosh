"""Owner's panel inside the bot: numbers, shops, and support actions on one user. Only ADMIN_ID gets in."""
from __future__ import annotations

import re

from .. import texts
from .base import Base
from .menu import button
from .shops import CODE
from .signup import iran_mobile


def forward_source(msg: dict) -> tuple[dict, dict, bool]:
    """(sender, chat, is it a forward). Telegram puts all of it in `forward_origin`, Bale in `forward_*` fields."""
    origin = msg.get("forward_origin") or {}
    sender = msg.get("forward_from") or origin.get("sender_user") or {}
    chat = msg.get("forward_from_chat") or origin.get("chat") or origin.get("sender_chat") or {}
    return sender, chat, any(k in msg for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date"))


def full_name(person: dict) -> str:
    return " ".join(filter(None, (person.get("first_name"), person.get("last_name")))).strip()


def parse_shop(args: list[str]) -> tuple[str, str, str] | None:
    """(code or "", owner's phone, name) from "[CODE] PHONE NAME", or None if it is not that.

    A code is public, so it must not be the owner's number.
    """
    code = ""
    if args and re.search("[a-z]", args[0].lower()) and CODE.match(args[0].lower()):
        code, args = args[0].lower(), args[1:]
    phone = iran_mobile(args[0]) if args else None
    if not phone or len(args) < 2 or phone[-10:] in code:
        return None
    return code, phone, " ".join(args[1:])[:40]


class AdminPanel(Base):
    """The panel's buttons, and the same work as typed commands. The caller lets only the admin in."""

    def show_panel(self, admin: int) -> None:
        self.api.send(admin, texts.ADMIN_TITLE, [
            [button(texts.A_STATS, "adm:stats"), button(texts.A_SHOPS, "adm:shops")],
            [button(texts.A_USER, "adm:find"), button(texts.A_NEWSHOP, "adm:newshop")]])

    def shop_from_message(self, admin: int, msg: dict) -> bool:
        """While a new shop is awaited: a forwarded message gives its name, a contact card the owner's number too.

        The shop belongs to whoever proves that number, so without a number there is no shop.
        """
        contact = msg.get("contact") or {}
        sender, chat, forwarded = forward_source(msg)
        step, _, draft = self._pending.get(admin, "").partition(":")
        if step != "newshop" or not (forwarded or contact):
            return False
        if contact:
            code, _, name = draft.partition(":")
            name = name or full_name(contact)
            phone = iran_mobile(str(contact.get("phone_number", "")))
        elif chat.get("id") and not sender:
            code, name, phone = (chat.get("username") or "").lower(), chat.get("title") or "", None
        elif sender.get("id") and not sender.get("is_bot"):
            known = self.db.wallet(self.account(sender["id"]))
            code, name, phone = "", full_name(sender) or sender.get("username") or "", known and known["phone"]
        else:
            self.api.send(admin, texts.A_NO_SENDER)  # still waiting: forward another one or type it
            return True
        if phone and name:
            self._pending.pop(admin, None)
            self.make_shop(admin, code, phone, name[:40])
        else:
            self._pending[admin] = f"newshop:{code if CODE.match(code) else ''}:{name[:40]}" if name else "newshop"
            self.api.send(admin, texts.ask_owner_phone(name[:40]) if name else texts.A_ASK_SHOP)
        return True

    def make_shop(self, admin: int, code: str, phone: str, name: str) -> None:
        """One shop per number. The link carries only the code, never the number."""
        old = self.db.shop_of_phone(phone)
        if old:
            return self.api.send(admin, texts.shop_exists(old["name"], self.hub.links(old["code"])))
        if not CODE.match(code) or phone[-10:] in code:
            code = ""
        code = code or self.free_code()
        while not self.db.add_shop(code, phone, name):
            code = self.free_code()
        owner = self.db.shop(code)["owner_id"]
        self.api.send(admin, texts.shop_made(name, self.hub.links(code), phone, bool(owner)))
        for account in self.db.accounts(owner) if owner else []:
            self.tell(account, texts.shop_yours(name))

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
        elif waiting and waiting.startswith("newshop:"):
            _, code, name = waiting.split(":", 2)
            phone = iran_mobile(text)
            if phone:
                self.make_shop(admin, code, phone, name)
            else:
                self._pending[admin] = waiting
                self.api.send(admin, texts.ask_owner_phone(name))
        elif waiting == "newshop":
            shop = parse_shop(text.split())
            if not shop:
                self._pending[admin] = "newshop"
                self.api.send(admin, texts.A_ASK_SHOP)
            elif shop[0] and self.db.shop(shop[0]):
                self.api.send(admin, texts.A_CODE_TAKEN)
            else:
                self.make_shop(admin, *shop)
        return waiting is not None

    def admin_command(self, user_id: int, command: str, args: list[str]) -> bool:
        """/newshop [CODE] PHONE NAME, /shops, /payout CODE TOMAN. Returns True if it was one of these."""
        if command == "/newshop":
            shop = parse_shop(args)
            if not shop:
                reply = "/newshop [CODE] PHONE NAME\nCODE: a-z 0-9 _ (3 to 20), not the phone number"
            elif shop[0] and self.db.shop(shop[0]):
                reply = "this code is taken"
            else:
                self.make_shop(user_id, *shop)
                return True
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
        elif action in ("show", "free", "money", "block", "unblock") and re.fullmatch(r"-?[0-9]+", arg):
            user_id = int(arg)
            if action == "free":
                self.db.grant(user_id, free=1)
            elif action == "money":
                self.db.grant(user_id, toman=self.cfg.price_toman)
            elif action in ("block", "unblock"):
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
