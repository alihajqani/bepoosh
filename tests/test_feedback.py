"""What we learn from customers: why a photo was refused at first look, and whether they liked the picture."""
import pytest

from bepoosh import texts
from bepoosh.ai.replies import Check, ProviderError
from helpers import choices, consent, press, send_me, try_on


def looks(db):
    return [tuple(row) for row in db._conn.execute("SELECT account, result FROM looks ORDER BY id")]


def test_every_first_look_leaves_its_reason(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files.update(dict.fromkeys(("p2", "p3", "p4"), bale.files["p1"]))
    send_me(bot)
    ai.person = Check(problem="none")
    send_me(bot, "p2")
    ai.person = Check(advice="half")
    send_me(bot, "p3")
    ai.error = ProviderError("temporary", "down")
    send_me(bot, "p4")
    assert looks(db) == [(1, "ok"), (1, "none"), (1, "half"), (1, "error")]
    assert db.stats()["looks_refused_today"] == 2  # our own failure is not a refusal


def test_an_unreadable_photo_is_recorded_too(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files["p1"] = b"not a picture"
    send_me(bot)
    assert looks(db) == [(1, "unreadable")]


def test_a_record_that_fails_does_not_silence_the_answer(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot)

    def broken(*a):
        raise OSError("disk full")
    monkeypatch.setattr(db, "add_look", broken)
    send_me(bot)
    assert bale.texts(1)[-1] == texts.PERSON_GOOD


def test_the_customer_says_good_or_bad_and_the_last_word_counts(env):
    bot, bale, ai, db = env
    consent(bot)
    try_on(bot)
    assert {"good:1", "bad:1"} <= {d for _, _, rows in bale.sent for row in rows or [] for b in row
                                   for d in [b.get("callback_data")]}
    before = db.user(1)["free"], db.user(1)["balance"]
    for _ in range(2):
        press(bot, 1, "good:1")
    assert bale.texts(1)[-1] == texts.RATED_GOOD
    assert (db.stats()["liked"], db.stats()["disliked"]) == (1, 0)
    press(bot, 1, "bad:1")
    assert "share:1:0" in choices(bale) or "share:1:1" in choices(bale)  # the question about sharing still comes
    assert (db.stats()["liked"], db.stats()["disliked"]) == (0, 1)
    assert before == (db.user(1)["free"], db.user(1)["balance"])


def test_bad_counts_even_when_the_photos_are_gone(env):
    bot, bale, ai, db = env
    consent(bot)
    try_on(bot)
    db.forget_samples(1)
    press(bot, 1, "bad:1")
    assert db.stats()["disliked"] == 1 and bale.texts(1)[-1] == texts.RATED_BAD_LATE


@pytest.mark.parametrize("data", ["good:1", "bad:1"])
def test_nobody_rates_the_picture_of_someone_else(env, data):
    bot, bale, ai, db = env
    consent(bot)
    consent(bot, 2)
    try_on(bot)
    press(bot, 2, data)
    assert db.stats()["liked"] == db.stats()["disliked"] == 0
    assert bale.texts(2)[-1] == texts.SHARE_LATE
