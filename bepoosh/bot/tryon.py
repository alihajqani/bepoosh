"""A photo arrives: look at the person, or reserve the charge and make the try-on in a worker thread."""
from __future__ import annotations

import logging
import math

from .. import texts
from ..ai.fitting import Fitting, NotGood
from ..ai.photos import BadImage, prepare
from ..ai.replies import Check, ProviderError
from ..messenger import MessengerError
from .first_look import FirstLook, Held, known, read_check
from .menu import SUPPORT, button
from .payments import Payments
from .sharing import Sharing
from .steps import CANCEL, ITEM, PERSON

log = logging.getLogger("bepoosh")
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}


class Unusable(Exception):
    """A photo we cannot work with; `notice` tells the person what to send instead, `role` whose photo it was."""

    def __init__(self, cause: Exception, notice: str, role: str):
        super().__init__(str(cause))
        self.notice, self.role = notice, role


class TryOns(FirstLook, Payments, Sharing):
    @staticmethod
    def _photo_id(msg: dict) -> str | None:
        if msg.get("photo"):
            best = max(msg["photo"], key=lambda p: (p.get("width", 0) * p.get("height", 0), p.get("file_size", 0)))
            return best["file_id"]
        document = msg.get("document") or {}
        return document.get("file_id") if document.get("mime_type") in IMAGE_MIMES else None

    def on_photo(self, user_id: int, file_id: str) -> None:
        role = self._waiting_for.get(user_id)
        self.take(user_id, role, file_id) if role else self.ask_which(user_id, file_id)

    def take(self, user_id: int, role: str, file_id: str) -> bool:
        """Use a photo of a known kind. False if it could not be used now; then its step stays open."""
        self._waiting_for.pop(user_id, None)
        self.drop_held(user_id)
        if role == PERSON:
            self.new_person(user_id, file_id)
            return True
        user = self.db.user(user_id)
        if not user["person_file"]:
            self.ask(user_id, ITEM)  # says that the person comes first
            return False
        if self.start(user_id, user["person_file"], file_id, read_check(user)):
            return True
        self._waiting_for[user_id] = ITEM
        return False

    def pick_piece(self, user_id: int, data: str) -> None:
        """The answer to "which piece of this outfit?", as "top:TOKEN"."""
        want, _, token = data.partition(":")
        if want in texts.PIECES:
            self.go_on(user_id, token, want)

    def go_on(self, user_id: int, token: str, want: str = "") -> None:
        """The customer uses the photos we advised against, and pays for the picture, good or not.

        Only the advice is skipped, no safety check is. With `want` they only answered which piece they mean, which
        accepts nothing.
        """
        held, user = self.held(user_id), self.db.user(user_id)
        if not held or held.token != token:
            if user_id in self._working:
                return self.api.send(user_id, texts.BUSY)
            return self.api.send(user_id, texts.GOT_PERSON if user["person_file"] else texts.FIRST_STEP,
                                 self.next_step(user_id))
        self._waiting_for.pop(user_id, None)  # we had asked for a better photo
        if not held.garment and not held.check:  # tiny, dark or blurred: the AI has not seen it yet
            self.drop_held(user_id)
            return self.new_person(user_id, held.person, accept=True)
        if user["person_file"] != held.person:
            self.db.set_person(user_id, held.person)
            if held.check:
                self.keep_check(user_id, held.person, held.check)
        if not held.garment:
            self.drop_held(user_id)
            return self.api.send(user_id, texts.GOT_PERSON, self.next_step(user_id) + [CANCEL])
        self.drop_held(user_id)  # first: the job may ask the next question and hold the photos again
        if not self.start(user_id, held.person, held.garment, held.check, held.accept if want else True,
                          want or held.want):
            self._held[user_id] = held  # no credit, for example: the button still works after a top-up

    def start(self, user_id: int, person: str, garment: str, seen: Check | None, accept: bool = False,
              want: str = "") -> bool:
        """Reserve the charge and open a job, or say why not. `seen`: the first look at the person, if there was one."""
        job_id, reason = self.db.reserve(user_id, self.cfg.daily_free_limit, self.cfg.daily_user_attempts,
                                         self.cfg.price_toman)
        if job_id is None:
            self.refuse(user_id, reason)
            return False
        self._working[user_id] = person
        try:
            self.api.call("sendChatAction", chat_id=user_id, action="upload_photo", retries=0)
        except MessengerError:
            pass
        self._safe_send(user_id, texts.working(self.wait_minutes()))
        self.pool.submit(self.run_job, job_id, user_id, person, garment, seen, accept, want)
        return True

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

    def run_job(self, job_id: int, user_id: int, person_file: str, garment_file: str, seen: Check | None = None,
                accept: bool = False, want: str = "") -> None:
        """Runs in a worker thread. Every way out closes the job, and all but "done" give the charge back."""
        fitting = Fitting(self.ai, f"job {job_id}")
        status, reason, notice, buttons = "failed", "", texts.FAILED, None
        try:
            photos, user = self.load_photos(user_id, person_file, garment_file), self.db.user(user_id)
            if not seen and user["person_file"] == person_file:
                seen = read_check(user)  # looked at while this job was waiting
            good = fitting.check(*photos, seen, accept, want)
            if fitting.person.fine and not seen:
                self.keep_check(user_id, person_file, fitting.person)
            if good:
                sent = self.api.send_photo(user_id, fitting.make(), None)
                status = "done"
                if self.close(job_id, user_id, "done", "", fitting):
                    notice = self.receipt(job_id, user_id)
                    if not fitting.best:
                        notice = texts.WARNED_RESULT + "\n\n" + notice
                    self.watch_costs(fitting)
                    buttons = [[button(texts.M_ITEM, "cmd:/item"), button(texts.M_ME, "cmd:/me")]]
                    buttons += self.bad_result_button(job_id, user_id, person_file, garment_file,
                                                      self._photo_id(sent or {}))
            else:
                status = "rejected"
                reason, notice, buttons = self.rejection(user_id, person_file, garment_file, fitting,
                                                              accept, want)
        except Unusable as error:
            reason, notice, buttons = str(error)[:300], error.notice, self.ask_again(user_id, error.role)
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
                self.close(job_id, user_id, status, reason, fitting)
        if not buttons:  # nothing the customer can put right with another photo
            buttons = self.next_step(user_id) + ([SUPPORT] if status == "failed" else [])
        self._safe_send(user_id, notice, buttons)
        if status == "done":
            self.maybe_offer_buy(user_id)

    def close(self, job_id: int, user_id: int, status: str, reason: str, fitting: Fitting) -> bool:
        self._working.pop(user_id, None)  # first: once the job is closed, the next one may begin
        return self.db.finish(job_id, status, reason, fitting.cost.usd, fitting.cost.toman)

    def load_photos(self, user_id: int, person_file: str, garment_file: str) -> tuple[bytes, bytes]:
        """Both photos, cleaned for the AI."""
        try:
            person = self.api.download(person_file)
        except MessengerError as error:
            if error.code not in (400, 404):
                raise
            self.db.forget_person(user_id, person_file)
            raise Unusable(error, texts.FILE_GONE, PERSON) from error
        try:
            person = prepare(person)
        except BadImage as error:
            self.db.forget_person(user_id, person_file)
            raise Unusable(error, texts.UNREADABLE + " " + texts.REFUNDED, PERSON) from error
        garment = self.api.download(garment_file)
        try:
            return person, prepare(garment)
        except BadImage as error:
            raise Unusable(error, texts.BAD_PHOTO, ITEM) from error

    def rejection(self, user_id: int, person_file: str, garment_file: str, fitting: Fitting,
                  accept: bool, want: str) -> tuple[str, str, list]:
        """The first look stopped the job: the reason for our records, what the customer reads, and the buttons.

        A photo of the person that will not do is forgotten, so the next photo is taken as the new one.
        """
        about_person = not fitting.person.fine
        check: Check = fitting.person if about_person else fitting.item
        user = self.db.user(user_id)
        if fitting.choose:
            buttons = self.ask_again(user_id, ITEM)  # another photo of an item is welcome too
            if user["person_file"] != person_file:
                return "item: which piece", texts.ASK_ITEM + " " + texts.REFUNDED, buttons
            held = Held(person_file, user["person_at"], known(fitting.person), garment_file, accept)
            return "item: which piece", texts.WHICH_PIECE, self.hold_choice(user_id, held) + buttons
        if about_person:
            self.db.forget_person(user_id, person_file)
        buttons = self.ask_again(user_id, PERSON if about_person else ITEM)
        reason = f"{'person' if about_person else 'item'}: {check.advice if check.problem == 'ok' else check.problem}"
        if check.problem != "ok":
            notice = (texts.OWN_PROBLEMS if about_person else texts.GARMENT_PROBLEMS)[check.problem]
        elif user["person_file"] != person_file:  # replaced, deleted or run out meanwhile: nothing to go on with
            notice = (texts.WEAK_PERSON if about_person else texts.WEAK_ITEM)[check.advice]
        else:
            notice = texts.better_person(check.advice, again=True) if about_person else texts.better_item(check.advice)
            held = Held(person_file, user["person_at"], known(fitting.person), garment_file, want=want)
            return reason, notice, self.hold(user_id, held) + buttons
        return reason, notice + " " + texts.REFUNDED, buttons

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
        if not fitting.sent.cost.toman:
            self.alert("cost", "AvalAI sent no estimated_cost: the real cost and margin are unknown")
