"""A photo arrives: remember the person, or reserve the charge and make the try-on in a worker thread."""
from __future__ import annotations

import logging
import math

from .. import texts
from ..ai.fitting import Fitting, NotGood
from ..ai.photos import BadImage, prepare
from ..ai.replies import ProviderError, Verdict
from ..messenger import MessengerError
from .menu import button
from .payments import Payments
from .sharing import Sharing

log = logging.getLogger("bepoosh")
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}


class Unusable(Exception):
    """A photo we cannot work with; `notice` tells the person what to send instead."""

    def __init__(self, cause: Exception, notice: str):
        super().__init__(str(cause))
        self.notice = notice


class TryOns(Payments, Sharing):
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
            return self.api.send(user_id, texts.GOT_PERSON)
        job_id, reason = self.db.reserve(user_id, self.cfg.daily_free_limit, self.cfg.daily_user_attempts,
                                         self.cfg.price_toman)
        if job_id is None:
            return self.refuse(user_id, reason)
        try:
            self.api.call("sendChatAction", chat_id=user_id, action="upload_photo", retries=0)
        except MessengerError:
            pass
        self._safe_send(user_id, texts.working(self.wait_minutes()))
        self.pool.submit(self.run_job, job_id, user_id, person, file_id)

    def wait_minutes(self) -> int:
        """Rough wait for the newest job. AvalAI's request limit is the bottleneck: up to 2 pictures per try-on."""
        jobs, per_minute = self.db.running(), self.cfg.avalai_rpm * max(1, len(self.cfg.avalai_keys))
        return math.ceil(2 * jobs / per_minute if per_minute else jobs / (2 * self.cfg.workers))

    def refuse(self, user_id: int, reason: str) -> None:
        if reason == "no_credit":
            return self.show_wallet(user_id, texts.no_credit(self.cfg.price_toman))
        if reason == "free_full":
            return self.show_wallet(user_id, texts.FREE_FULL)
        self.api.send(user_id, texts.BUSY if reason == "busy" else texts.TOO_MANY)

    def run_job(self, job_id: int, user_id: int, person_file: str, garment_file: str) -> None:
        """Runs in a worker thread. Every way out closes the job, and all but "done" give the charge back."""
        fitting = Fitting(self.ai, f"job {job_id}")
        status, reason, notice, buttons = "failed", "", texts.FAILED, None
        try:
            verdict = fitting.check(*self.load_photos(user_id, person_file, garment_file))
            if verdict.ok:
                sent = self.api.send_photo(user_id, fitting.make(), None)
                status = "done"
                if self.db.finish(job_id, "done", "", fitting.cost.usd, fitting.cost.toman):
                    notice = self.receipt(job_id, user_id)
                    buttons = [[button(texts.BTN_NEW_PERSON, "newme")]]
                    self.watch_costs(fitting)
                    buttons = self.bad_result_button(job_id, user_id, person_file, garment_file,
                                                     self._photo_id(sent or {})) + buttons
            else:
                status, reason = "rejected", f"{verdict.person}/{verdict.garment}"
                notice = self.rejection(user_id, person_file, verdict)
        except Unusable as error:
            reason, notice = str(error)[:300], error.notice
            log.warning("job %s failed: %s", job_id, reason)
        except NotGood as error:
            reason, notice = str(error)[:300], texts.NOT_REAL_ENOUGH
            log.warning("job %s failed: %s", job_id, reason)
        except (MessengerError, BadImage) as error:
            reason = str(error)[:300]
            log.warning("job %s failed: %s", job_id, reason)
        except ProviderError as error:
            reason = str(error)[:300]
            log.error("job %s provider error: %s", job_id, reason)
            if error.kind == "account":
                notice = texts.SERVICE_DOWN
                self.alert("account", "AvalAI refused the key or credit: " + reason)
        except Exception as error:
            reason = type(error).__name__
            log.exception("job %s crashed", job_id)
        finally:
            if status != "done":
                self.db.finish(job_id, status, reason, fitting.cost.usd, fitting.cost.toman)
        self._safe_send(user_id, notice, buttons)
        if status == "done":
            self.maybe_offer_buy(user_id)

    def load_photos(self, user_id: int, person_file: str, garment_file: str) -> tuple[bytes, bytes]:
        """Both photos, cleaned for the AI."""
        try:
            person = self.api.download(person_file)
        except MessengerError as error:
            if error.code not in (400, 404):
                raise
            self.db.forget_person(user_id, person_file)
            raise Unusable(error, texts.FILE_GONE) from error
        garment = self.api.download(garment_file)
        try:
            return prepare(person), prepare(garment)
        except BadImage as error:
            raise Unusable(error, texts.BAD_PHOTO) from error

    def rejection(self, user_id: int, person_file: str, verdict: Verdict) -> str:
        """Why the safety check said no. A refused photo of the person is forgotten; a refused item is not kept."""
        if verdict.person == "ok":
            return texts.GARMENT_PROBLEMS[verdict.garment] + " " + texts.REFUNDED
        self.db.forget_person(user_id, person_file)
        return texts.OWN_PROBLEMS[verdict.person] + " " + texts.REFUNDED

    def receipt(self, job_id: int, user_id: int) -> str:
        user, job = self.db.user(user_id), self.db.job(job_id)
        if job["kind"] == "shop":
            return texts.AFTER_SPONSORED
        return texts.after_result(job["charged"], user["free"], user["balance"], self.cfg.price_toman)

    def watch_costs(self, fitting: Fitting) -> None:
        each = fitting.cost.toman / fitting.made  # a second picture is rare and expected
        if each > self.cfg.price_toman * 0.6:
            self.alert("margin", f"one try-on cost {int(each)} toman against a price of "
                                 f"{self.cfg.price_toman}: check the dollar rate or the price")
        if not fitting.best.cost.toman:
            self.alert("cost", "AvalAI sent no estimated_cost: the real cost and margin are unknown")
