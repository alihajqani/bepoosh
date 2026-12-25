"""Every photo has its own button, so it is always known whose photo it is, and every step can be cancelled."""
import pytest

from bepoosh import texts
from bepoosh.ai.photos import BadImage
from bepoosh.ai.replies import Check, ProviderError
from helpers import (choices, consent, go_on, later, paying, press, say, send, send_item, send_me, top_up, try_on)

CANCEL = "cmd:/cancel"


def which(bale, user=1):
    """The two answers under the last question "is this you or a garment?"."""
    mine, item, cancel = choices(bale, user)
    assert mine.startswith("which:person:") and item.startswith("which:item:") and cancel == CANCEL
    return mine, item


# ---- the way it is meant to go

def test_a_whole_try_on_with_the_buttons(env):
    bot, bale, ai, db = env
    consent(bot)
    assert texts.M_ME in bale.texts(1)[-1] and texts.M_ME in str(bale.markups[-1])  # told which button is first
    press(bot, 1, "cmd:/me")
    assert bale.texts(1)[-1] == texts.ASK_PERSON and choices(bale) == [CANCEL]
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.PERSON_GOOD and choices(bale) == ["cmd:/item", CANCEL]
    press(bot, 1, "cmd:/item")
    assert bale.texts(1)[-1] == texts.ASK_ITEM and choices(bale) == [CANCEL]
    send(bot, "g1")
    assert len(bale.photos) == 1
    assert "cmd:/item" in choices(bale) and "cmd:/me" in choices(bale)  # the next garment, or another person


def test_the_buttons_at_the_bottom_do_the_same(env):
    bot, bale, ai, db = env
    consent(bot)
    assert [texts.M_ME, texts.M_ITEM] in bot.menu_rows(1)
    say(bot, 1, texts.M_ME)
    send(bot, "p1")
    say(bot, 1, texts.M_ITEM)
    send(bot, "g1")
    assert len(bale.photos) == 1


@pytest.mark.parametrize("old", ["📷 عکس جدید از خودم", None])
def test_buttons_from_before_this_change_still_work(env, old):
    """They stay on people's screens until the bot sends a new keyboard."""
    bot, bale, ai, db = env
    consent(bot)
    say(bot, 1, old) if old else press(bot, 1, "newme")
    assert bale.texts(1)[-1] == texts.ASK_PERSON


def test_the_old_photo_stays_until_the_new_one_is_here(env):
    bot, bale, ai, db = env
    consent(bot)
    send_me(bot, "p1")
    press(bot, 1, "cmd:/me")
    press(bot, 1, CANCEL)
    assert db.user(1)["person_file"] == "p1"
    send_item(bot, "g1")
    assert len(bale.photos) == 1


def test_the_item_button_without_a_person_asks_for_the_person(env):
    bot, bale, ai, db = env
    consent(bot)
    press(bot, 1, "cmd:/item")
    assert bale.texts(1)[-1] == texts.PERSON_FIRST + texts.ASK_PERSON
    send(bot, "p1")
    assert db.user(1)["person_file"] == "p1"


def test_a_text_instead_of_the_photo_repeats_the_question(env):
    bot, bale, ai, db = env
    consent(bot)
    for command, question in (("cmd:/me", texts.ASK_PERSON), ("cmd:/item", texts.ASK_ITEM)):
        press(bot, 1, command)
        say(bot, 1, "سلام")
        assert bale.texts(1)[-1] == question and choices(bale) == [CANCEL]
        send(bot, "p1")


# ---- cancel

@pytest.mark.parametrize("steps", [["cmd:/me"], ["cmd:/me", "p1", "cmd:/item"], ["cmd:/me", "p1"], ["p1"]])
def test_cancel_closes_the_step_and_costs_nothing(env, steps):
    bot, bale, ai, db = env
    consent(bot)
    for step in steps:
        press(bot, 1, step) if ":" in step else send(bot, step)
    assert CANCEL in choices(bale)
    press(bot, 1, CANCEL)
    assert bale.texts(1)[-1] == texts.cancelled(bool(db.user(1)["person_file"]))
    assert texts.M_ME in str(bale.markups[-1])  # the way back
    before = db.user(1)["free"]
    send(bot, "g1")
    assert bale.texts(1)[-1] == texts.WHICH and not bale.photos and db.user(1)["free"] == before


def test_cancel_under_the_advice_takes_the_offer_away(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="cut")
    try_on(bot)
    assert choices(bale)[1:] == [CANCEL]
    offer = go_on(bale)
    press(bot, 1, CANCEL)
    press(bot, 1, offer)
    assert not bale.photos and db.user(1)["balance"] == 50_000


def test_cancel_during_the_making_says_that_it_is_too_late(env):
    bot, bale, ai, db = paying(env)
    make = ai.try_on
    ai.try_on = lambda *a: (press(bot, 1, CANCEL), make(*a))[1]
    try_on(bot)
    assert texts.CANCEL_LATE in bale.texts(1) and len(bale.photos) == 1 and db.user(1)["balance"] == 25_000


# ---- a photo without a button

def test_a_photo_without_a_button_is_asked_about_not_thrown_away(env):
    bot, bale, ai, db = env
    consent(bot)
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.WHICH and db.user(1)["person_file"] is None and not ai.checked
    press(bot, 1, which(bale)[0])
    assert db.user(1)["person_file"] == "p1"
    send(bot, "g1")
    press(bot, 1, which(bale)[1])
    assert len(bale.photos) == 1


def test_two_photos_at_once(env):
    bot, bale, ai, db = env
    consent(bot)
    press(bot, 1, "cmd:/me")
    send(bot, "p1")
    send(bot, "g1")
    press(bot, 1, which(bale)[1])
    assert db.user(1)["person_file"] == "p1" and len(bale.photos) == 1


def test_two_photos_without_a_button_can_be_answered_in_any_order(env):
    bot, bale, ai, db = env
    consent(bot)
    send(bot, "p1")
    first = which(bale)
    send(bot, "g1")
    second = which(bale)
    press(bot, 1, second[1])
    assert bale.texts(1)[-1] == texts.PERSON_FIRST + texts.ASK_PERSON and not bale.photos
    press(bot, 1, first[0])
    press(bot, 1, second[1])  # still there
    assert len(bale.photos) == 1


def test_an_answer_works_once_for_its_owner_and_for_ten_minutes(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot, 1)
    consent(bot, 2)
    send(bot, "p1")
    mine = which(bale)[0]
    press(bot, 2, mine)
    assert db.user(2)["person_file"] is None and bale.texts(2)[-1] == texts.PHOTO_GONE
    press(bot, 1, mine)
    press(bot, 1, mine)
    assert ai.checked == ["person"] and bale.texts(1)[-1] == texts.PHOTO_GONE
    send(bot, "g1")
    late = which(bale)[1]
    later(monkeypatch, 11 * 60)
    press(bot, 1, late)
    assert not bale.photos and bale.texts(1)[-1] == texts.PHOTO_GONE
    bot.forget_photos()
    assert not bot._unsorted


def test_delete_my_photo_forgets_the_unanswered_one_too(env):
    bot, bale, ai, db = env
    consent(bot)
    send(bot, "p1")
    mine = which(bale)[0]
    press(bot, 1, "cmd:/delete")
    press(bot, 1, mine)
    assert db.user(1)["person_file"] is None and not bot._unsorted


# ---- the step stays open while we still need the photo

@pytest.mark.parametrize("item", [Check("underwear"), Check("none"), Check(advice="covered")])
def test_after_a_refused_item_the_next_photo_is_the_item(env, item):
    bot, bale, ai, db = paying(env)
    ai.item = item
    try_on(bot)
    assert CANCEL in choices(bale)
    ai.item = Check()
    send(bot, "g2")
    assert len(bale.photos) == 1 and db.user(1)["person_file"] == "p1"


def test_an_unreadable_photo_is_asked_for_again(env):
    bot, bale, ai, db = paying(env)
    good = dict(bale.files)
    bale.files.update(p1=b"junk", g1=b"junk")
    send_me(bot, "p1")
    assert bale.texts(1)[-1] == texts.UNREADABLE and choices(bale) == [CANCEL]
    send(bot, "g2")  # a good file, taken as the person
    assert db.user(1)["person_file"] == "g2"
    send_item(bot, "g1")
    assert bale.texts(1)[-1] == texts.BAD_PHOTO and choices(bale) == [CANCEL]
    bale.files = good
    send(bot, "g1")
    assert len(bale.photos) == 1


def test_no_money_or_a_running_job_keeps_the_step_open(env):
    bot, bale, ai, db = env
    consent(bot)
    db.grant(1, free=-2)
    try_on(bot)
    assert not bale.photos and "topup:0" in choices(bale)
    top_up(bot, db)
    send(bot, "g1")
    assert len(bale.photos) == 1


def test_an_item_that_arrives_after_the_person_ran_out_is_not_taken_as_the_person(env, monkeypatch):
    bot, bale, ai, db = paying(env)
    send_me(bot, "p1")
    press(bot, 1, "cmd:/item")
    later(monkeypatch, 11 * 60)
    send(bot, "g1")
    assert db.user(1)["person_file"] is None and db.user(1)["balance"] == 50_000
    assert bale.texts(1)[-1] == texts.RAN_OUT + texts.ASK_PERSON


def test_a_slow_look_does_not_close_the_step_the_customer_opened(env):
    bot, bale, ai, db = env
    consent(bot)
    waiting = []
    bot.quick = type("Later", (), {"submit": staticmethod(lambda fn, *a: waiting.append((fn, a)))})()
    send_me(bot, "p1")
    press(bot, 1, "cmd:/item")
    waiting[0][0](*waiting[0][1])
    send(bot, "g1")
    assert len(bale.photos) == 1


def test_a_finished_job_does_not_change_the_step_the_customer_opened(env):
    """While the picture is made they press "my photo"; then the garment turns out to be refused."""
    bot, bale, ai, db = env
    consent(bot)
    look = ai.check_item
    ai.item = Check("none")
    ai.check_item = lambda photo, want="": (press(bot, 1, "cmd:/me"), look(photo))[1]
    try_on(bot)
    send(bot, "g2")
    assert db.user(1)["person_file"] == "g2"


# ---- nothing ends without a next step

@pytest.mark.parametrize("error", [ProviderError("busy", "x"), ProviderError("account", "x"), ValueError("bug"),
                                   BadImage("x")])
def test_a_failed_job_offers_the_item_button(env, error):
    bot, bale, ai, db = paying(env)
    ai.try_on = lambda *a: (_ for _ in ()).throw(error)
    try_on(bot)
    assert db.user(1)["balance"] == 50_000 and "cmd:/item" in choices(bale)


def test_after_a_restart_an_open_step_is_only_asked_about(env):
    bot, bale, ai, db = env
    consent(bot)
    press(bot, 1, "cmd:/me")
    bot._waiting_for.clear()
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.WHICH
