"""Receiving updates for ever, whatever happens to the network, and the hourly housekeeping."""
from __future__ import annotations

import logging
import threading
import time

from .. import texts
from ..accounts import platform_of
from ..db.base import PERSON_TTL
from .payments import Payments
from .sharing import Sharing

log = logging.getLogger("bepoosh")


class Polling(Payments, Sharing):
    def handle(self, update: dict) -> None:
        raise NotImplementedError  # Bot decides what an update means

    def connect(self) -> None:
        """Learn the bot's own name. Keeps trying, so a messenger that is down at start is picked up later."""
        delay = 1
        while self.platform not in self.hub.names:
            try:
                self.hub.names[self.platform] = self.api.call("getMe")["username"]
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
        for user_id in self.db.cut_off_looks():
            if platform_of(user_id) == self.platform and user_id not in interrupted:
                self._safe_send(user_id, texts.GOT_PERSON)
        offset, last_cleanup, delay = self.db.offset(self.platform), 0.0, 1
        while True:
            if housekeeper:
                self.forget_photos()
            try:
                updates = self.api.updates(offset)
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
                if getattr(error, "unknown", False):  # only an invoice gets here: see Messenger.send
                    notice = texts.INVOICE_UNSURE
        user_id = (msg.get("from") or query.get("from") or {}).get("id")
        if payment:
            self.payment_alert(self.account(user_id), payment,
                               "failed 4 times, check the balance before adding it by hand")
        elif user_id and (query or (msg.get("chat") or {}).get("type", "private") == "private"):
            self._safe_send(self.account(user_id), notice)

    def forget_photos(self) -> None:
        """Runs before every request for updates, so at least about once a minute."""
        try:
            self.db.forget_old_photos()
            self.db.forget_old_samples()
        except Exception:
            log.exception("old photos not forgotten")
        for account, held in list(self._held.items()):
            if time.time() - held.at > PERSON_TTL:
                self._held.pop(account, None)

    def housekeeping(self) -> None:
        unbalanced = set(self.db.unbalanced())
        if unbalanced - self._unbalanced:
            self.alert(f"ledger:{sorted(unbalanced)}",
                       f"wallet does not match its payments, grants and charges for users {sorted(unbalanced)}")
        self._unbalanced = unbalanced
        self.sharing_housekeeping()


def run_all(bots: list[Polling]) -> None:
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
