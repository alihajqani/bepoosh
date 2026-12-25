"""A bad result: with the customer's permission the admin sees its photos for one day, then the bot deletes them."""
from __future__ import annotations

import logging
import time

from .. import texts
from ..accounts import platform_of
from ..ai.photos import BadImage, prepare
from ..messenger import MessengerError
from .base import Base
from .menu import button

log = logging.getLogger("bepoosh")
BUSY = (0, 429, 500, 502, 503, 504)  # worth another try later
GIVE_UP = 47 * 3600  # neither messenger deletes a message older than 48 hours


class Sharing(Base):
    def rating_buttons(self, job_id: int, user_id: int, person: str, garment: str, result: str | None) -> list:
        """The row under a delivered picture: good or bad. "Bad" needs an admin who can look at the photos."""
        row = [button(texts.BTN_GOOD_RESULT, f"good:{job_id}")]
        if result and self.hub.admins:
            self.db.keep_sample(job_id, user_id, person, garment, result)
            row.append(button(texts.BTN_BAD_RESULT, f"bad:{job_id}"))
        return [row]

    def sharing_button(self, user_id: int, data: str) -> None:
        """good:JOB and bad:JOB record an opinion; bad:JOB also asks for the photos,
        share:JOB:1 agrees to the promised reward, share:JOB:0 agrees without one, noshare:JOB."""
        action, job, promised = (data.split(":") + ["", ""])[:3]
        if not job.isdecimal() or len(job) > 15:
            return
        job_id = int(job)
        if action == "noshare":
            had_agreed = self.db.forget_sample(job_id, user_id)
            self.pool.submit(self.remove_shown)
            return self.api.send(user_id, texts.SHARE_TAKEN_BACK if had_agreed else texts.SHARE_NO)
        if action in ("good", "bad"):
            rated = self.db.rate(job_id, user_id, action == "good")
            if action == "good":
                return self.api.send(user_id, texts.RATED_GOOD if rated else texts.SHARE_LATE)
            sample = self.db.sample(job_id, user_id)
            if not sample:
                return self.api.send(user_id, texts.RATED_BAD_LATE if rated else texts.SHARE_LATE)
            if sample["agreed_at"]:
                return self.api.send(user_id, texts.SHARE_AGAIN)
            return self.ask_share(user_id, job_id, self.cfg.share_reward if self.db.reward_due(job_id) else 0)
        outcome, toman = self.db.agree(job_id, user_id, self.cfg.share_reward, promised == "1")
        if outcome == "no_reward":
            return self.ask_share(user_id, job_id, 0, texts.REWARD_USED + "\n\n")
        if outcome != "ok":
            return self.api.send(user_id, texts.SHARE_AGAIN if outcome == "again" else texts.SHARE_LATE)
        self.pool.submit(self.show_team, job_id, user_id)
        self.api.send(user_id, texts.shared(toman, self.db.user(user_id)["balance"]))

    def ask_share(self, user_id: int, job_id: int, reward: int, intro: str = "") -> None:
        self.api.send(user_id, intro + texts.ask_share(reward), [
            [button(texts.BTN_SHARE, f"share:{job_id}:{int(reward > 0)}"),
             button(texts.BTN_NO_SHARE, f"noshare:{job_id}")]])

    def show_team(self, job_id: int, account: int) -> None:
        """Send the three photos to one admin. Runs in a worker thread; housekeeping repeats what did not finish."""
        try:
            for name, label in texts.SAMPLE_PHOTOS.items():
                sample = self.db.sample(job_id, account)
                if not sample or sample["shown_at"]:
                    break  # taken back, or already done
                self.show_photo(job_id, account, name, sample[f"{name}_file"], texts.sample_caption(job_id, label))
            else:
                self.db.sample_shown(job_id)
        except MessengerError as error:
            log.warning("photos of job %s did not reach the admin yet: %s", job_id, error)
        except Exception:
            log.exception("showing job %s failed", job_id)
        self.remove_shown()

    def show_photo(self, job_id: int, account: int, name: str, file_id: str, caption: str) -> None:
        """Downloaded and sent again, because a file id works only for the bot that received it."""
        admin = self.hub.admins[0]
        try:
            photo = self.hub.clients[platform_of(account)].download(file_id)
            if name != "result":
                photo = prepare(photo)  # without the place and time a phone writes into its photos
        except (MessengerError, BadImage) as error:
            if getattr(error, "code", None) in BUSY:
                raise
            return self.alert(f"sample:{job_id}:{name}", f"job {job_id}: the {name} photo is not available: {error}")
        try:
            sent = self.hub.clients[platform_of(admin)].send_photo(admin, photo, caption, once=True)
        except MessengerError as error:
            if not error.unknown:
                raise
            return self.alert(f"sample:{job_id}:{name}", f"job {job_id}: the {name} photo may have arrived here, but "
                                                         "the bot cannot delete it. Delete it by hand within a day")
        self.db.add_shown(admin, sent["message_id"], job_id, account)

    def remove_shown(self) -> None:
        """Delete from the admin's chat every photo whose day is over or whose owner took it back."""
        for row in self.db.shown_too_long():
            chat, message_id = row["chat"], row["message_id"]
            try:
                self.hub.clients[platform_of(chat)].call("deleteMessage", chat_id=chat, message_id=message_id)
                self.db.drop_shown(chat, message_id)
            except (MessengerError, KeyError) as error:
                log.warning("photo message %s of job %s not deleted: %s", message_id, row["job_id"], error)
                if getattr(error, "code", 0) in BUSY and time.time() - row["sent_at"] < GIVE_UP:
                    continue  # the next housekeeping tries again
                # Dropped already: another thread has just deleted it. Not found: the admin did.
                if self.db.drop_shown(chat, message_id) and "not found" not in str(error):
                    self.alert(f"shown:{row['job_id']}", f"the bot could not delete the photos of job {row['job_id']}. "
                                                         "If they are still in the chat, delete them by hand")

    def sharing_housekeeping(self) -> None:
        self.pool.submit(self.remove_shown)
        if self.hub.admins:
            for row in self.db.samples_waiting():
                self.pool.submit(self.show_team, row["job_id"], row["account"])
