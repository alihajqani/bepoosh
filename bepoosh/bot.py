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
from .accounts import BALE, TELEGRAM, account_id, platform_of, raw_id
from .admin import AdminPanel, forward_source
from .ai import Cost, Provider, ProviderError, serious
from .bale import Bale, BaleError
from .config import Config
from .db import DB
from .hub import Hub
from .shops import ShopCommands

log = logging.getLogger("bepoosh")
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
IRAN_MOBILE = re.compile(r"^989[0-9]{9}$")
PICTURES = 2  # a try-on that comes out wrong is made once more, then sent if its faults are small, or refunded


class NotGood(Exception):
    """No picture of this try-on was close enough to the real person."""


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
    """The bot on one messenger. `user_id` in every handler is an account id (see accounts.py)."""

    def __init__(self, config: Config, bale: Bale, db: DB, ai: Provider, username: str = "bepoosh_bot",
                 platform: str = BALE, hub: Hub | None = None):
        self.platform, self.hub = platform, hub or Hub()
        self.hub.clients[platform] = bale
        if username:
            self.hub.names[platform] = username
        if config.admin_id:
            self.hub.admins.append(config.admin_id)
        if config.wallet_token:
            self.hub.payers.append(platform)
        self._pending: dict[int, str] = {}  # panel questions waiting for the admin's answer
        self.cfg, self.bale, self.db, self.ai = config, bale, db, ai
        self.pool = ThreadPoolExecutor(max_workers=config.workers)
        self._unbalanced: set[int] = set()  # wallets already reported

    # ---- main loop -------------------------------------------------------------------
    def account(self, raw: int) -> int:
        return account_id(self.platform, raw)

    def run(self) -> None:
        run_all([self])

    def connect(self) -> None:
        """Learn the bot's own name. Keeps trying, so a messenger that is down at start is picked up later."""
        delay = 1
        while self.platform not in self.hub.names:
            try:
                self.hub.names[self.platform] = self.bale.call("getMe")["username"]
                log.info("connected to %s as @%s", self.platform, self.hub.names[self.platform])
            except Exception as error:
                delay = self.wait_out(error, delay)

    def wait_out(self, error: Exception, delay: int) -> int:
        """Pause after a failed request and return the next, longer pause. Tells the admin after about a minute."""
        log.warning("%s is not answering: %s", self.platform, error)
        if delay >= 60:
            self.alert(f"down:{self.platform}", f"{self.platform} has not answered for a minute: {error}")
        time.sleep(delay)
        return min(delay * 2, 60)

    def poll(self, interrupted: list[int] = (), housekeeper: bool = True) -> None:
        """Receive updates for ever. `interrupted`: accounts whose job was cut off by the last stop."""
        self.connect()
        for user_id in interrupted:
            self._safe_send(user_id, texts.RESTARTED)
        offset, last_cleanup, delay = self.db.offset(self.platform), 0.0, 1
        while True:
            try:
                updates = self.bale.updates(offset)
                delay = 1
            except Exception as error:
                delay = self.wait_out(error, delay)
                continue
            for update in updates:  # Bale cancels a payment that is not answered in 10 seconds
                if "pre_checkout_query" in update:
                    self.process(update)
            for update in updates:
                if "pre_checkout_query" not in update:
                    self.process(update)
                offset = update["update_id"] + 1
                try:  # after every update: a crash must not replay a photo that was already charged
                    self.db.set_offset(offset, self.platform)
                except Exception:
                    log.exception("offset %s not saved", offset)
            if housekeeper and time.time() - last_cleanup > 3600:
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
        notice = texts.ERROR
        for attempt in range(4 if payment else 1):
            time.sleep(attempt)
            try:
                return self.handle(update)
            except Exception as error:
                log.exception("update %s failed", update.get("update_id"))
                if getattr(error, "unknown", False):  # only an invoice gets here: see Bale.send
                    notice = texts.INVOICE_UNSURE
        user_id = (msg.get("from") or query.get("from") or {}).get("id")
        if payment:
            self.payment_alert(self.account(user_id), payment, "failed 4 times, check the balance before adding it by hand")
        elif user_id and (query or (msg.get("chat") or {}).get("type", "private") == "private"):
            self._safe_send(self.account(user_id), notice)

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
        user_id = self.account(msg["from"]["id"])
        user = self.db.user(user_id)
        if "successful_payment" in msg:
            return self.on_paid(user_id, msg["successful_payment"])
        text = (msg.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        command = texts.MENU_COMMANDS.get(text, command)
        if command == "/id":
            return self.bale.send(user_id, str(raw_id(user_id)))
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
        return self.bottom_keyboard([[{"text": label} for label in row] for row in self.menu_rows(user_id)])

    def bottom_keyboard(self, rows: list) -> dict:
        # Without this Telegram stretches the buttons over half the screen; Bale does not document it.
        return {"keyboard": rows, **({"resize_keyboard": True} if self.platform == TELEGRAM else {})}

    def send_menu(self, user_id: int) -> None:
        """One message carries one markup: the first sets the bottom keyboard, the second has inline buttons."""
        self.bale.send(user_id, texts.MENU_READY, markup=self.keyboard(user_id))
        self.bale.send(user_id, texts.HELP, [
            [{"text": label, "callback_data": "cmd:" + texts.MENU_COMMANDS[label]} for label in row]
            for row in self.menu_rows(user_id)])

    def ask_phone(self, user_id: int, text: str = texts.ASK_PHONE) -> None:
        self.bale.send(user_id, text, markup=self.bottom_keyboard(
            [[{"text": texts.BTN_PHONE, "request_contact": True}]]))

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
        granted = self.db.verify_phone(user_id, phone)
        user = self.db.user(user_id)
        if user["blocked"]:
            return self.bale.send(user_id, texts.BLOCKED)
        if user["id"] == own_wallet:
            self.bale.send(user_id, texts.phone_ok(granted), markup=self.keyboard(user_id))
            return None if granted else self.show_wallet(user_id)
        self.bale.send(user_id, texts.wallet_joined(user["free"], user["balance"], self.cfg.price_toman),
                       markup=self.keyboard(user_id))
        for other in self.db.accounts(user_id):
            if other != user_id:
                self.tell(other, texts.account_joined(user_id))
        self.maybe_offer_buy(user_id)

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
        """Rough wait for the newest job. AvalAI's request limit is the bottleneck: up to 2 pictures per try-on."""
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
                view, best = images.View(person, verdict.body), None
                for made in range(1, PICTURES + 1):
                    try:
                        result = self.ai.try_on(view.photo, garment, view.body_width, verdict.item)
                    except ProviderError as error:
                        if not best:
                            raise
                        log.warning("job %s: second try failed, the first picture is sent: %s", job_id, error)
                        break
                    cost += result.cost
                    found, price = self.ai.flaws(view.photo, result.image, garment, view.body_width)
                    cost += price
                    if not serious(found):
                        best = result
                    if not found:
                        break
                    log.warning("job %s: picture %s is not good enough: %s", job_id, made, ", ".join(found))
                if not best:
                    notice = texts.NOT_REAL_ENOUGH
                    raise NotGood("quality: " + ", ".join(found))
                self.bale.send_photo(user_id, view.put_back(best.image), None)
                status = "done"
                if self.db.finish(job_id, "done", "", cost.usd, cost.toman):
                    user, job = self.db.user(user_id), self.db.job(job_id)
                    notice = (texts.AFTER_SPONSORED if job["kind"] == "shop" else
                              texts.after_result(job["charged"], user["free"], user["balance"],
                                                 self.cfg.price_toman))
                    buttons = [[{"text": texts.BTN_NEW_PERSON, "callback_data": "newme"}]]
                    if cost.toman / made > self.cfg.price_toman * 0.6:  # a second picture is rare and expected
                        self.alert("margin", f"one try-on cost {cost.toman // made} toman against a price of "
                                             f"{self.cfg.price_toman}: check the dollar rate or the price")
                    if not best.cost.toman:
                        self.alert("cost", "AvalAI sent no estimated_cost: the real cost and margin are unknown")
        except ProviderError as error:
            reason = str(error)[:300]
            log.error("job %s provider error: %s", job_id, reason)
            if error.kind == "account":
                notice = texts.SERVICE_DOWN
                self.alert("account", "AvalAI refused the key or credit: " + reason)
        except (BaleError, images.BadImage, NotGood) as error:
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
        user_id, data = self.account(query["from"]["id"]), query.get("data", "")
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
        elsewhere = None if on else self.pay_elsewhere(texts.BTN_TOPUP_BALE)
        text = texts.wallet(user["free"], user["balance"], price, on, self.cfg.support_contact, bool(elsewhere))
        if intro:
            text = intro + "\n\n" + text
        rows = [[{"text": texts.topup_label(t, price), "callback_data": f"topup:{i}"}]
                for i, t in enumerate(self.cfg.topups)] if on else elsewhere
        self.bale.send(user_id, text, rows)

    def pay_elsewhere(self, label: str) -> list | None:
        """A button to the bot that takes payments, when this one does not."""
        link = self.hub.pay_link(self.platform)
        return [[{"text": label, "url": link}]] if link else None

    def send_invoice(self, user_id: int, index: int) -> None:
        if not self.cfg.wallet_token or not 0 <= index < len(self.cfg.topups):
            return self.bale.send(user_id, texts.buy_off(self.cfg.support_contact))
        toman, price = self.cfg.topups[index], self.cfg.price_toman
        payload, rial = self.db.new_order(user_id, toman)
        self.ask_payment(user_id, texts.TOPUP_TITLE, texts.topup_description(toman, price), payload, rial)

    def ask_payment(self, user_id: int, title: str, description: str, payload: str, rial: int) -> None:
        if self.cfg.test_topup:  # Bale lets only the bot's owner pay with a test token
            return self.on_paid(user_id, {"invoice_payload": payload, "total_amount": rial,
                                          "telegram_payment_charge_id": f"test:{payload}",
                                          "provider_payment_charge_id": "test"})
        self.bale.invoice(chat_id=user_id, title=title, description=description, payload=payload,
                          provider_token=self.cfg.wallet_token, prices=[{"label": title, "amount": rial}])

    def on_pre_checkout(self, query: dict) -> None:
        user_id = self.account(query["from"]["id"])
        ok = self.db.order_matches(query.get("invoice_payload", ""), user_id, query.get("total_amount", -1))
        blocked = self.db.user(user_id)["blocked"]
        ok = ok and not blocked
        self.bale.call("answerPreCheckoutQuery", pre_checkout_query_id=query["id"], ok=ok,
                       error_message=None if ok else texts.BLOCKED if blocked else texts.CHECKOUT_REFUSED,
                       timeout=4, retries=1)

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
        self.bale.send(user_id, texts.paid_ok(toman, user["balance"], self.cfg.price_toman,
                                              self.cfg.test_topup))

    def payment_alert(self, user_id: int, payment: dict, problem: str) -> None:
        """Someone paid and got nothing: tell both sides. Each payment has its own alert key, so none is muted."""
        charge = payment.get("telegram_payment_charge_id") or payment.get("provider_payment_charge_id")
        self.alert(f"payment:{user_id}:{charge}", f"payment {charge} of user {user_id} {problem}: {payment}")
        self._safe_send(user_id, texts.payment_problem(self.cfg.support_contact))

    # ---- helpers ---------------------------------------------------------------------
    def _safe_send(self, user_id: int, text: str, buttons: list | None = None) -> None:
        self.hub.send(user_id, text, buttons)

    def tell(self, account: int, text: str) -> None:
        """Message any account. The other messenger is used from the pool: if it hangs, this one goes on."""
        if platform_of(account) == self.platform:
            self._safe_send(account, text)
        else:
            self.pool.submit(self.hub.send, account, text)

    def alert(self, key: str, text: str) -> None:
        """Tell the admin on every messenger, at most once per hour per kind."""
        log.error("ALERT %s", text)
        if self.hub.admins and not self.hub.muted(key):
            for admin in self.hub.admins:
                self.tell(admin, "⚠️ " + text[:500])


def run_all(bots: list[Bot]) -> None:
    """Run every messenger in this process, each in its own thread, so one being down does not stop the other.

    One process on purpose: recovery below would refund the live jobs of a second one, and AvalAI's request
    limit is counted in memory.
    """
    interrupted = bots[0].db.recover()
    for bot in reversed(bots):
        args = ([a for a in interrupted if platform_of(a) == bot.platform], bot is bots[0])
        if bot is bots[0]:
            bot.poll(*args)
        else:
            threading.Thread(target=bot.poll, args=args, name=bot.platform, daemon=True).start()
