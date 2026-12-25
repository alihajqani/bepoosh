"""The bot on one messenger: which part answers which message or button."""
from __future__ import annotations

from .. import texts
from ..accounts import raw_id
from ..messenger import MessengerError
from .admin import AdminPanel, forward_source
from .menu import SUPPORT, button
from .polling import Polling
from .shops import Shops
from .signup import Signup
from .steps import ITEM, PERSON
from .support import Support
from .tryon import TryOns


class Bot(Polling, Signup, TryOns, Shops, AdminPanel, Support):
    """`user_id` in every handler is an account id (see accounts.py). Each parent class is one file of this folder."""

    def handle(self, update: dict) -> None:
        if "message" in update:
            self.on_message(update["message"])
        elif "callback_query" in update:
            self.on_callback(update["callback_query"])
        elif "pre_checkout_query" in update:
            self.on_pre_checkout(update["pre_checkout_query"])

    def on_message(self, msg: dict) -> None:
        if (msg.get("chat") or {}).get("type", "private") != "private" or "from" not in msg:
            return
        user_id = self.account(msg["from"]["id"])
        user = self.db.user(user_id)
        if "successful_payment" in msg:
            return self.on_paid(user_id, msg["successful_payment"])
        text = (msg.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        command = texts.MENU_COMMANDS.get(text, command)
        if command == "/id":
            return self.api.send(user_id, str(raw_id(user_id)))
        if command == "/stats" and self.is_admin(user_id):
            return self.api.send(user_id, "\n".join(f"{k}: {v}" for k, v in self.db.stats().items()))
        if command == "/support":
            return self.ask_support(user_id, msg["from"])
        if user["blocked"]:
            return self.api.send(user_id, texts.BLOCKED, [SUPPORT])
        if self.is_admin(user_id):
            if self.shop_from_message(user_id, msg):
                return
            if command or msg.get("photo"):
                self._pending.pop(user_id, None)  # a button or command cancels an open question
            elif text and self.admin_input(user_id, text):
                return
        args = text.split()[1:] if text.startswith("/") else []
        if command in ("/start", "/code") and args:
            self.arrive(user_id, args[0], typed=command == "/code")
        if self.is_admin(user_id) and self.admin_command(user_id, command, args):
            return
        if not user["consent_at"]:
            if command == "/start" or text or self._photo_id(msg):
                self.api.send(user_id, texts.WELCOME, [[button(texts.ACCEPT, "accept")]])
            return
        if not user["phone"]:
            if msg.get("contact"):
                return self.on_contact(user_id, msg["contact"], forward_source(msg)[2])
            return self.ask_phone(user_id)
        self.run_command(user_id, command, args, msg)

    def run_command(self, user_id: int, command: str, args: list, msg: dict) -> None:
        """Everything a ready user can do, from a typed command, a bottom button or an inline button."""
        user = self.db.user(user_id)
        if command == "/panel" and self.is_admin(user_id):
            return self.show_panel(user_id)
        if command in ("/help", "/start"):
            return self.send_menu(user_id)
        if command == "/shop":
            return self.show_shop(user_id)
        if command == "/code":
            return None if args else self.api.send(user_id, texts.CODE_HELP)
        if command in ("/wallet", "/balance", "/buy"):
            return self.show_wallet(user_id)
        if command in ("/me", "/item"):
            return self.ask(user_id, PERSON if command == "/me" else ITEM)
        if command == "/cancel":
            return self.cancel(user_id)
        if command == "/delete":
            self.close_steps(user_id)
            self.db.set_person(user_id, None)
            self.db.forget_samples(user_id)
            self.pool.submit(self.remove_shown)
            return self.api.send(user_id, texts.DELETED, markup=self.keyboard(user_id))
        file_id = self._photo_id(msg)
        if file_id:
            return self.on_photo(user_id, file_id)
        if user_id in self._waiting_for:
            return self.ask(user_id, self._waiting_for[user_id])
        self.api.send(user_id, texts.GOT_PERSON if user["person_file"] else texts.FIRST_STEP,
                      markup=self.keyboard(user_id))

    def on_callback(self, query: dict) -> None:
        user_id, data = self.account(query["from"]["id"]), query.get("data", "")
        try:
            self.api.call("answerCallbackQuery", callback_query_id=query["id"], retries=0)
        except MessengerError:
            pass
        user = self.db.user(user_id)
        if data in ("support", "cmd:/support"):
            return self.ask_support(user_id, query["from"])
        if user["blocked"]:
            return self.api.send(user_id, texts.BLOCKED, [SUPPORT])
        if data.startswith("adm:"):
            return self.admin_button(user_id, data)
        if data.startswith("cmd:") and data[4:] in texts.MENU_COMMANDS.values():
            if not user["consent_at"] or not user["phone"]:
                return None
            return self.run_command(user_id, data[4:], [], {})
        if data == "accept":
            self.db.accept_terms(user_id)
            if user["phone"]:
                self.api.send(user_id, texts.ACCEPTED, self.next_step(user_id))
            else:
                self.ask_phone(user_id)
        elif data.startswith("anyway:"):
            self.go_on(user_id, data[7:])
        elif data.startswith("piece:"):
            self.pick_piece(user_id, data[6:])
        elif data == "newme" and user["phone"]:  # under results from before the two photo buttons
            self.run_command(user_id, "/me", [], {})
        elif data.startswith("which:"):
            self.sort_photo(user_id, data[6:])
        elif data.startswith(("good:", "bad:", "share:", "noshare:")):
            self.sharing_button(user_id, data)
        elif data == "wallet":
            self.show_wallet(user_id)
        elif data.startswith("plan:"):
            self.send_plan_invoice(user_id, data)
        elif data.startswith("topup:") and data[6:].isdigit():
            self.send_invoice(user_id, int(data[6:]))
