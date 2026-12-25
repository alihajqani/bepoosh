"""A customer lets the team see the photos of a bad result for one day, and gets a small reward."""
from dataclasses import replace

import pytest

from bepoosh import texts
from bepoosh.accounts import TELEGRAM
from bepoosh.bot import Bot
from bepoosh.config import check_ranges, for_telegram, load
from bepoosh.messenger import MessengerError
from helpers import ADMIN, FakeMessenger, accept, consent, inline, later, press, say, share_phone, top_up, try_on

REWARD = 5_000
HOUR = 3600


def paid_try(env, user=1, charge="ch1"):
    """A delivered try-on that was paid from the wallet. Returns its job id."""
    bot, bale, ai, db = env
    if not db.user(user)["phone"]:
        consent(bot, user)
        db.grant(user, free=-db.user(user)["free"])
        top_up(bot, db, user, 1, charge)
    try_on(bot, user)
    db.set_person(user, None)
    return db._one("SELECT MAX(id) FROM jobs")[0]


def buttons(bale):
    return [b["callback_data"] for _, _, rows in bale.sent for row in rows or [] for b in row if "callback_data" in b]


def to_admin(bale):
    return [photo for chat, photo in bale.photos if chat == ADMIN]


def refuse_delete(bale, error):
    real = bale.call

    def call(method, **params):
        real(method, **params)
        if method == "deleteMessage":
            raise error
    bale.call = call


# ---- asking

def test_every_result_has_a_button_for_a_bad_one(env):
    job = paid_try(env)
    assert f"bad:{job}" in buttons(env[1])


def test_nothing_is_shown_to_the_team_before_the_customer_agrees(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    press(bot, 1, f"bad:{job}")
    assert bale.texts(1)[-1] == texts.ask_share(REWARD)
    assert f"share:{job}:1" in buttons(bale) and f"noshare:{job}" in buttons(bale)
    assert not to_admin(bale) and db.user(1)["balance"] == 75_000


def test_agreeing_shows_three_photos_and_pays_once(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    press(bot, 1, f"bad:{job}")
    press(bot, 1, f"share:{job}:1")
    press(bot, 1, f"share:{job}:1")  # tapped twice, or Bale sent it twice
    photos = to_admin(bale)
    assert len(photos) == 3 and photos[2] == b"RESULT"
    assert db.user(1)["balance"] == 75_000 + REWARD and not db.unbalanced()
    assert texts.shared(REWARD, 80_000) in bale.texts(1) and bale.texts(1)[-1] == texts.SHARE_AGAIN


def test_refusing_changes_nothing_and_drops_the_photos(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    press(bot, 1, f"noshare:{job}")
    assert bale.texts(1)[-1] == texts.SHARE_NO
    press(bot, 1, f"share:{job}:1")
    assert bale.texts(1)[-1] == texts.SHARE_LATE
    assert not to_admin(bale) and db.user(1)["balance"] == 75_000


def test_a_free_try_is_asked_without_a_reward(env):
    bot, bale, ai, db = env
    consent(bot)
    try_on(bot)
    press(bot, 1, "bad:1")
    assert bale.texts(1)[-1] == texts.ask_share(0) and "تومان" not in texts.ask_share(0)
    press(bot, 1, "share:1:0")
    assert len(to_admin(bale)) == 3 and db.user(1)["balance"] == 0
    assert texts.shared(0, 0) in bale.texts(1)


def test_one_reward_a_day_and_nobody_is_paid_less_than_promised(env, monkeypatch):
    bot, bale, ai, db = env
    first, second = paid_try(env), paid_try(env)
    press(bot, 1, f"bad:{first}")
    press(bot, 1, f"bad:{second}")  # both questions promise money
    press(bot, 1, f"share:{first}:1")
    press(bot, 1, f"share:{second}:1")
    assert bale.texts(1)[-1] == texts.REWARD_USED + "\n\n" + texts.ask_share(0)
    assert len(to_admin(bale)) == 3 and db.user(1)["balance"] == 50_000 + REWARD
    press(bot, 1, f"share:{second}:0")  # agrees without the money
    assert len(to_admin(bale)) == 6 and db.user(1)["balance"] == 50_000 + REWARD
    later(monkeypatch, 24 * HOUR)
    third = paid_try(env)
    press(bot, 1, f"share:{third}:1")
    assert db.user(1)["balance"] == 25_000 + 2 * REWARD and not db.unbalanced()


def test_the_daily_reward_belongs_to_the_phone_number(cfg, db, env):
    bot, bale, ai, _ = env
    telegram = Bot(for_telegram(cfg), FakeMessenger(), db, ai, "tg", TELEGRAM, bot.hub)
    inline(telegram)
    telegram.api.files = dict(bale.files)
    first = paid_try(env)
    accept(telegram, 7)
    share_phone(telegram, 7, "09120000001")
    try_on(telegram, 7)
    press(bot, 1, f"share:{first}:1")
    press(telegram, 7, f"bad:{first + 1}")
    assert telegram.api.texts(-7)[-1] == texts.ask_share(0)


def test_photos_from_telegram_reach_the_admin_in_bale(cfg, db, env):
    bot, bale, ai, _ = env
    telegram = Bot(for_telegram(cfg), FakeMessenger(), db, ai, "tg", TELEGRAM, bot.hub)
    inline(telegram)
    telegram.api.files = dict(bale.files)
    consent(telegram, 7)
    try_on(telegram, 7)
    bale.files.clear()  # a file id of one bot is worth nothing to the other
    press(telegram, 7, "share:1:0")
    assert len(to_admin(bale)) == 3


def test_someone_else_cannot_share_the_photos(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    consent(bot, 2)
    press(bot, 2, f"share:{job}:1")
    press(bot, 2, f"bad:{job}")
    assert not to_admin(bale) and bale.texts(2)[-1] == texts.SHARE_LATE and db.user(2)["balance"] == 0


@pytest.mark.parametrize("data", ["bad:", "bad:x", "bad:²", "share:1", "share::1", "noshare:x", "bad:99999999999999999999"])
def test_a_broken_button_does_no_harm(env, data):
    consent(env[0])
    press(env[0], 1, data)
    assert not to_admin(env[1])


def test_without_an_admin_nobody_is_asked(env):
    bot, bale, ai, db = env
    bot.hub.admins.clear()
    assert f"bad:{paid_try(env)}" not in buttons(bale)


# ---- one day

def test_photos_leave_the_admin_chat_within_a_day(env, monkeypatch):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    bot.housekeeping()
    assert not bale.deleted()
    later(monkeypatch, 23 * HOUR + 60)  # housekeeping runs every hour, so this is the last run within the day
    bot.housekeeping()
    bot.housekeeping()
    assert bale.deleted() == [(ADMIN, 2), (ADMIN, 3), (ADMIN, 4)]


def test_without_permission_file_ids_are_forgotten_after_ten_minutes(env, monkeypatch):
    bot, bale, ai, db = env
    job = paid_try(env)
    later(monkeypatch, 11 * 60)
    press(bot, 1, f"share:{job}:1")  # too late, even before the cleaning
    assert bale.texts(1)[-1] == texts.SHARE_LATE and not db._one("SELECT COUNT(*) FROM grants WHERE job IS NOT NULL")[0]
    bot.forget_photos()
    assert db._one("SELECT COUNT(*) FROM samples")[0] == 0
    press(bot, 1, f"bad:{job}")
    assert bale.texts(1)[-1] == texts.RATED_BAD_LATE


def test_with_permission_file_ids_stay_for_a_day(env, monkeypatch):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    for hours, left in ((23, 1), (2, 0)):
        later(monkeypatch, hours * HOUR)
        bot.forget_photos()
        assert db._one("SELECT COUNT(*) FROM samples")[0] == left


def test_delete_my_photo_also_takes_back_what_was_shared(env):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    say(bot, 1, "/delete")
    assert len(bale.deleted()) == 3 and db._one("SELECT COUNT(*) FROM samples")[0] == 0


def test_no_after_yes_takes_the_photos_back(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    press(bot, 1, f"share:{job}:1")
    press(bot, 1, f"noshare:{job}")
    assert len(bale.deleted()) == 3 and bale.texts(1)[-1] == texts.SHARE_TAKEN_BACK


# ---- when something fails

def test_photos_that_did_not_reach_the_admin_are_sent_later(env, monkeypatch):
    bot, bale, ai, db = env
    job = paid_try(env)
    bale.photo_error = MessengerError("sendPhoto", 502, "bad gateway")
    press(bot, 1, f"share:{job}:1")
    assert db.user(1)["balance"] == 75_000 + REWARD and not to_admin(bale)  # the customer did their part
    bale.photo_error = None
    bot.housekeeping()
    assert not to_admin(bale)  # too soon: the first attempt may still be running
    later(monkeypatch, HOUR)
    bot.housekeeping()
    bot.housekeeping()
    assert len(to_admin(bale)) == 3


def test_a_photo_that_is_gone_is_reported_and_not_tried_for_ever(env, monkeypatch):
    bot, bale, ai, db = env
    job = paid_try(env)
    del bale.files["g1"]
    press(bot, 1, f"share:{job}:1")
    assert len(to_admin(bale)) == 2 and any("garment" in t for t in bale.texts(ADMIN))
    later(monkeypatch, HOUR)
    bot.housekeeping()
    assert len(to_admin(bale)) == 2


def test_deleting_is_tried_again_when_the_messenger_is_down(env, monkeypatch):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    real = bale.call
    refuse_delete(bale, MessengerError("deleteMessage", 0, "ConnectionError"))
    later(monkeypatch, 24 * HOUR)
    bot.housekeeping()
    assert not bale.texts(ADMIN)
    bale.call = real
    bale.calls.clear()
    bot.housekeeping()
    assert len(bale.deleted()) == 3


@pytest.mark.parametrize("error, after", [(MessengerError("deleteMessage", 400, "can't be deleted"), 24),
                                          (MessengerError("deleteMessage", 0, "ConnectionError"), 48)])
def test_admin_is_asked_to_delete_what_the_bot_cannot(env, monkeypatch, error, after):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    refuse_delete(bale, error)
    later(monkeypatch, after * HOUR)
    bot.housekeeping()
    told = [t for t in bale.texts(ADMIN) if "delete" in t]
    assert len(told) == 1
    bale.calls.clear()
    bot.housekeeping()
    assert not bale.deleted()


@pytest.mark.parametrize("error", [MessengerError("deleteMessage", 404, "Bad Request: message not found"),
                                   MessengerError("deleteMessage", 400, "Bad Request: message to delete not found")])
def test_no_alarm_when_the_admin_deleted_the_photo_first(env, monkeypatch, error):
    bot, bale, ai, db = env
    press(bot, 1, f"share:{paid_try(env)}:1")
    refuse_delete(bale, error)
    later(monkeypatch, 24 * HOUR)
    bot.housekeeping()
    assert not bale.texts(ADMIN) and not db.shown_too_long()


def test_a_photo_with_a_lost_answer_is_reported_because_the_bot_cannot_delete_it(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    bale.photo_error = MessengerError("sendPhoto", 0, "ReadTimeout", unknown=True)
    press(bot, 1, f"share:{job}:1")
    assert any("by hand" in t for t in bale.texts(ADMIN))


def test_taking_back_while_the_photos_are_on_their_way(env):
    bot, bale, ai, db = env
    job = paid_try(env)
    real = bale.send_photo

    def slow(chat, *a, **kw):
        if chat == ADMIN and not to_admin(bale):
            db.forget_samples(1)
        return real(chat, *a, **kw)
    bale.send_photo = slow
    press(bot, 1, f"share:{job}:1")
    assert len(to_admin(bale)) == len(bale.deleted()) == 1


# ---- settings

def test_the_reward_is_a_setting(env, monkeypatch, tmp_path):
    bot, bale, ai, db = env
    bot.cfg = replace(bot.cfg, share_reward=0)
    press(bot, 1, f"bad:{paid_try(env)}")
    assert bale.texts(1)[-1] == texts.ask_share(0)
    monkeypatch.setenv("SHARE_REWARD", "7000")
    assert load(str(tmp_path / "none")).share_reward == 7_000
    with pytest.raises(ValueError):
        check_ranges(replace(bot.cfg, share_reward=-1))
