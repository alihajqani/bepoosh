"""Bot logic: one handler per update type. Heavy work (AI calls) runs in a thread pool."""
from __future__ import annotations

import logging
import math
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from . import images, texts
from .admin import AdminPanel
from .ai import Cost, Provider, ProviderError
from .bale import Bale, BaleError
from .config import Config
from .db import DB
from .shops import ShopCommands

log = logging.getLogger("bepoosh")
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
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


class Bot(ShopCommands, AdminPanel):
    def __init__(self, config: Config, bale: Bale, db: DB, ai: Provider, username: str = "bepoosh_bot"):
        self.username = username
        self._pending: dict[int, str] = {}  # panel questions waiting for the admin's answer
        self.cfg, self.bale, self.db, self.ai = config, bale, db, ai
        self.pool = ThreadPoolExecutor(max_workers=config.workers)
        self._alerted: dict[str, float] = {}
        self._alert_lock = threading.Lock()
        self._unbalanced: set[int] = set()  # wallets already reported

    # ---- main loop -------------------------------------------------------------------
    def run(self) -> None:
        for user_id in self.db.recover():
            self._safe_send(user_id, texts.RESTARTED)
        offset, last_cleanup, delay = self.db.offset(), 0.0, 1
        while True:
            try:
                updates = self.bale.updates(offset)
                delay = 1
            except BaleError as error:
                log.warning("getUpdates failed: %s", error)
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            for update in updates:
                self.process(update)
                offset = update["update_id"] + 1
                try:  # after every update: a crash must not replay a photo that was already charged
                    self.db.set_offset(offset)
                except Exception:
                    log.exception("offset %s not saved", offset)
            if time.time() - last_cleanup > 3600:
                last_cleanup = time.time()
                try:
                    self.housekeeping()
                except Exception:
                    log.exception("housekeeping failed")

    def process(self, update: dict) -> None:
        """Handle one update; never raises, and never fails without telling anyone.

        A payment is retried, because Bale will not send it again and `DB.pay` counts it only once.
        """
        msg, query = update.get("message") or {}, update.get("callback_query") or {}
        payment = msg.get("successful_payment")
        for attempt in range(4 if payment else 1):
            time.sleep(attempt)
            try:
                return self.handle(update)
            except Exception:
                log.exception("update %s failed", update.get("update_id"))
        user_id = (msg.get("from") or query.get("from") or {}).get("id")
        if payment:
            self.payment_alert(user_id, payment, "failed 4 times, check the balance before adding it by hand")
        elif user_id and (query or (msg.get("chat") or {}).get("type", "private") == "private"):
            self._safe_send(user_id, texts.ERROR)

    def housekeeping(self) -> None:
        self.db.forget_old_photos()
        unbalanced = set(self.db.unbalanced())
        if unbalanced - self._unbalanced:
            self.alert(f"ledger:{sorted(unbalanced)}",
                       f"wallet does not match its payments, grants and charges for users {sorted(unbalanced)}")
        self._unbalanced = unbalanced

    def handle(self, update: dict) -> None:
        if "message" in update:
            self.on_message(update["message"])
        elif "callback_query" in update:
            self.on_callback(update["callback_query"])
        elif "pre_checkout_query" in update:
            self.on_pre_checkout(update["pre_checkout_query"])

    # ---- messages --------------------------------------------------------------------
    def on_message(self, msg: dict) -> None:
        if (msg.get("chat") or {}).get("type", "private") != "private" or "from" not in msg:
            return
        user_id = msg["from"]["id"]
        user = self.db.user(user_id)
        if "successful_payment" in msg:
            return self.on_paid(user_id, msg["successful_payment"])
        text = (msg.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        command = texts.MENU_COMMANDS.get(text, command)
        if command == "/id":
            return self.bale.send(user_id, str(user_id))
        if command == "/stats" and user_id == self.cfg.admin_id:
            return self.bale.send(user_id, "\n".join(f"{k}: {v}" for k, v in self.db.stats().items()))
        if user["blocked"]:
            return self.bale.send(user_id, texts.BLOCKED)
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
        if user_id == self.cfg.admin_id and self.admin_command(user_id, command, args):
            return
        if not user["consent_at"]:
            if command == "/start" or text or self._photo_id(msg):
                self.bale.send(user_id, texts.WELCOME, [[{"text": texts.ACCEPT, "callback_data": "accept"}]])
            return
        if not user["phone"]:
            if msg.get("contact"):
                return self.on_contact(user_id, msg["contact"])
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
            return None if args else self.bale.send(user_id, texts.CODE_HELP)
        if command in ("/wallet", "/balance", "/buy"):
            return self.show_wallet(user_id)
        if command == "/me":
            self.db.set_person(user_id, None)
            return self.bale.send(user_id, texts.PERSON_RESET, markup=self.keyboard(user_id))
        if command == "/delete":
            self.db.set_person(user_id, None)
            return self.bale.send(user_id, texts.DELETED, markup=self.keyboard(user_id))
        file_id = self._photo_id(msg)
        if file_id:
            return self.on_photo(user_id, file_id)
        self.bale.send(user_id, texts.ASK_PERSON if not user["person_file"] else texts.GOT_PERSON,
                       markup=self.keyboard(user_id))

    def menu_rows(self, user_id: int) -> list:
        rows = [[texts.M_WALLET, texts.M_NEW_PHOTO], [texts.M_DELETE, texts.M_HELP]]
        extra = [texts.M_SHOP] if self.db.shops(user_id) else []
        if self.is_admin(user_id):
            extra.append(texts.M_PANEL)
        return rows + [extra] if extra else rows

    def keyboard(self, user_id: int) -> dict:
        return {"keyboard": [[{"text": label} for label in row] for row in self.menu_rows(user_id)]}

    def send_menu(self, user_id: int) -> None:
        """One message carries one markup: the first sets the bottom keyboard, the second has inline buttons."""
        self.bale.send(user_id, texts.MENU_READY, markup=self.keyboard(user_id))
        self.bale.send(user_id, texts.HELP, [
            [{"text": label, "callback_data": "cmd:" + texts.MENU_COMMANDS[label]} for label in row]
            for row in self.menu_rows(user_id)])

    def ask_phone(self, user_id: int) -> None:
        keyboard = {"keyboard": [[{"text": texts.BTN_PHONE, "request_contact": True}]]}
        self.bale.send(user_id, texts.ASK_PHONE, markup=keyboard)

    def on_contact(self, user_id: int, contact: dict) -> None:
        phone = iran_mobile(str(contact.get("phone_number", "")))
        # A contact that names a different Bale user is somebody else's number.
        owner = contact.get("user_id")
        if not phone or (owner is not None and owner != user_id):
            return self.ask_phone_again(user_id)
        granted = self.db.verify_phone(user_id, phone)
        self.bale.send(user_id, texts.phone_ok(granted), markup=self.keyboard(user_id))
        if not granted:
            self.show_wallet(user_id)

    def ask_phone_again(self, user_id: int) -> None:
        keyboard = {"keyboard": [[{"text": texts.BTN_PHONE, "request_contact": True}]]}
        self.bale.send(user_id, texts.PHONE_BAD, markup=keyboard)

    @staticmethod
    def _photo_id(msg: dict) -> str | None:
        if msg.get("photo"):
            best = max(msg["photo"], key=lambda p: (p.get("width", 0) * p.get("height", 0), p.get("file_size", 0)))
            return best["file_id"]
        document = msg.get("document") or {}
        return document.get("file_id") if document.get("mime_type") in IMAGE_MIMES else None

    def on_photo(self, user_id: int, file_id: str) -> None:
        user = self.db.user(user_id)
        person = user["person_file"]
        if not person:
            self.db.set_person(user_id, file_id)
            return self.bale.send(user_id, texts.GOT_PERSON)
        job_id, reason = self.db.reserve(user_id, self.cfg.daily_free_limit, self.cfg.daily_user_attempts,
                                         self.cfg.price_toman)
        if job_id is None:
            return self.refuse(user_id, reason)
        try:
            self.bale.call("sendChatAction", chat_id=user_id, action="upload_photo", retries=0)
        except BaleError:
            pass
        self._safe_send(user_id, texts.working(self.wait_minutes()))
        self.pool.submit(self.run_job, job_id, user_id, person, file_id)

    def wait_minutes(self) -> int:
        """Rough wait for the newest job. AvalAI's request limit is the bottleneck: 2 requests per try-on."""
        jobs = self.db.running()
        return math.ceil(2 * jobs / self.cfg.avalai_rpm if self.cfg.avalai_rpm else jobs / (2 * self.cfg.workers))

    def refuse(self, user_id: int, reason: str) -> None:
        if reason == "no_credit":
            return self.show_wallet(user_id, texts.no_credit(self.cfg.price_toman))
        if reason == "free_full":
            return self.show_wallet(user_id, texts.FREE_FULL)
        self.bale.send(user_id, texts.BUSY if reason == "busy" else texts.TOO_MANY)

    # ---- the try-on job (runs in a worker thread) ------------------------------------
    def run_job(self, job_id: int, user_id: int, person_file: str, garment_file: str) -> None:
        status, reason, notice, buttons = "failed", "", texts.FAILED, None
        cost = Cost()
        try:
            try:
                person_raw = self.bale.download(person_file)
            except BaleError as error:
                if error.code in (400, 404):
                    self.db.forget_person(user_id, person_file)
                    notice = texts.FILE_GONE
                raise
            garment_raw = self.bale.download(garment_file)
            try:
                person, garment = images.prepare(person_raw), images.prepare(garment_raw)
            except images.BadImage:
                notice = texts.BAD_PHOTO
                raise
            verdict = self.ai.check(person, garment)
            cost += verdict.cost
            if not verdict.ok:
                status, reason = "rejected", f"{verdict.person}/{verdict.garment}"
                if verdict.person != "ok":
                    self.db.forget_person(user_id, person_file)
                    notice = texts.OWN_PROBLEMS[verdict.person]
                else:
                    notice = texts.GARMENT_PROBLEMS[verdict.garment]
                notice += " " + texts.REFUNDED
            else:
                result = self.ai.try_on(person, garment)
                cost += result.cost
                self.bale.send_photo(user_id, result.image, None)
                status = "done"
                if self.db.finish(job_id, "done", "", cost.usd, cost.toman):
                    user, job = self.db.user(user_id), self.db.job(job_id)
                    notice = (texts.AFTER_SPONSORED if job["kind"] == "shop" else
                              texts.after_result(job["charged"], user["free"], user["balance"],
                                                 self.cfg.price_toman))
                    buttons = [[{"text": texts.BTN_NEW_PERSON, "callback_data": "newme"}]]
                    if cost.toman > self.cfg.price_toman * 0.6:
                        self.alert("margin", f"one try-on cost {cost.toman} toman against a price of "
                                             f"{self.cfg.price_toman}: check the dollar rate or the price")
                    if not result.cost.toman:
                        self.alert("cost", "AvalAI sent no estimated_cost: the real cost and margin are unknown")
        except ProviderError as error:
            reason = str(error)[:300]
            log.error("job %s provider error: %s", job_id, reason)
            if error.kind == "account":
                notice = texts.SERVICE_DOWN
                self.alert("account", "AvalAI refused the key or credit: " + reason)
        except (BaleError, images.BadImage) as error:
            reason = str(error)[:300]
            log.warning("job %s failed: %s", job_id, reason)
        except Exception as error:
            reason = type(error).__name__
            log.exception("job %s crashed", job_id)
        finally:
            if status != "done":
                self.db.finish(job_id, status, reason, cost.usd, cost.toman)
        self._safe_send(user_id, notice, buttons)
        if status == "done":
            self.maybe_offer_buy(user_id)

    def maybe_offer_buy(self, user_id: int) -> None:
        user = self.db.user(user_id)
        if user["free"] == 0 and user["balance"] < self.cfg.price_toman and not self.db.sponsored(user_id):
            self.show_wallet(user_id, texts.no_credit(self.cfg.price_toman))

    # ---- callbacks -------------------------------------------------------------------
    def on_callback(self, query: dict) -> None:
        user_id, data = query["from"]["id"], query.get("data", "")
        try:
            self.bale.call("answerCallbackQuery", callback_query_id=query["id"], retries=0)
        except BaleError:
            pass
        user = self.db.user(user_id)
        if user["blocked"]:
            return self.bale.send(user_id, texts.BLOCKED)
        if data.startswith("adm:"):
            return self.admin_button(user_id, data)
        if data.startswith("cmd:") and data[4:] in texts.MENU_COMMANDS.values():
            if not user["consent_at"] or not user["phone"]:
                return None
            return self.run_command(user_id, data[4:], [], {})
        if data == "accept":
            user = self.db.user(user_id)
            self.db.accept_terms(user_id)
            if user["phone"]:
                self.bale.send(user_id, texts.ACCEPTED)
            else:
                self.ask_phone(user_id)
        elif data == "newme":
            self.db.set_person(user_id, None)
            self.bale.send(user_id, texts.PERSON_RESET)
        elif data == "wallet":
            self.show_wallet(user_id)
        elif data.startswith("plan:"):
            self.send_plan_invoice(user_id, data)
        elif data.startswith("topup:") and data[6:].isdigit():
            self.send_invoice(user_id, int(data[6:]))

    # ---- payments --------------------------------------------------------------------
    def show_wallet(self, user_id: int, intro: str | None = None) -> None:
        user, price, on = self.db.user(user_id), self.cfg.price_toman, bool(self.cfg.wallet_token)
        text = texts.wallet(user["free"], user["balance"], price, on, self.cfg.support_contact)
        if intro:
            text = intro + "\n\n" + text
        rows = [[{"text": texts.topup_label(t, price), "callback_data": f"topup:{i}"}]
                for i, t in enumerate(self.cfg.topups)] if on else None
        self.bale.send(user_id, text, rows)

    def send_invoice(self, user_id: int, index: int) -> None:
        if not self.cfg.wallet_token or not 0 <= index < len(self.cfg.topups):
            return self.bale.send(user_id, texts.buy_off(self.cfg.support_contact))
        toman, price = self.cfg.topups[index], self.cfg.price_toman
        payload, rial = self.db.new_order(user_id, toman)
        self.bale.call("sendInvoice", chat_id=user_id, title=texts.TOPUP_TITLE,
                       description=texts.topup_description(toman, price), payload=payload,
                       provider_token=self.cfg.wallet_token,
                       prices=[{"label": texts.TOPUP_TITLE, "amount": rial}])

    def on_pre_checkout(self, query: dict) -> None:
        ok = self.db.order_matches(query.get("invoice_payload", ""), query["from"]["id"],
                                   query.get("total_amount", -1))
        blocked = self.db.user(query["from"]["id"])["blocked"]
        ok = ok and not blocked
        self.bale.call("answerPreCheckoutQuery", pre_checkout_query_id=query["id"], ok=ok,
                       error_message=None if ok else texts.BLOCKED if blocked else texts.CHECKOUT_REFUSED,
                       retries=2)

    def on_paid(self, user_id: int, payment: dict) -> None:
        charge = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id")
        if not charge:
            return self.payment_alert(user_id, payment, "has no charge id")
        toman = self.db.pay(charge, payment.get("invoice_payload", ""), user_id,
                              payment.get("total_amount", 0), payment.get("provider_payment_charge_id", ""))
        if toman is None:
            return  # the same update arrived twice
        if toman == 0:
            return self.payment_alert(user_id, payment, "matches no order")
        order = self.db.order(payment.get("invoice_payload", ""))
        if order["shop"]:
            return self.plan_paid(user_id, order)
        user = self.db.user(user_id)
        self.bale.send(user_id, texts.paid_ok(toman, user["balance"], self.cfg.price_toman))

    def payment_alert(self, user_id: int, payment: dict, problem: str) -> None:
        """Someone paid and got nothing: tell both sides. Each payment has its own alert key, so none is muted."""
        charge = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id")
        self.alert(f"payment:{user_id}:{charge}", f"payment {charge} of user {user_id} {problem}: {payment}")
        self._safe_send(user_id, texts.payment_problem(self.cfg.support_contact))

    # ---- helpers ---------------------------------------------------------------------
    def _safe_send(self, user_id: int, text: str, buttons: list | None = None) -> None:
        try:
            self.bale.send(user_id, text, buttons)
        except BaleError as error:
            log.warning("send to %s failed: %s", user_id, error)

    def alert(self, key: str, text: str) -> None:
        """Tell the admin, at most once per hour per kind, so an outage cannot flood the chat."""
        log.error("ALERT %s", text)
        with self._alert_lock:
            if not self.cfg.admin_id or time.time() - self._alerted.get(key, 0) < 3600:
                return
            self._alerted[key] = time.time()
        self._safe_send(self.cfg.admin_id, "⚠️ " + text[:500])
