"""The support button: from every state it reaches the admin on both messengers, and never claims more than it did."""
import pytest

from bepoosh import texts
from bepoosh.messenger import MessengerError
from helpers import ADMIN, accept, choices, consent, later, msg, paying, press, say, top_up, try_on


def requests(bale):
    return [t for t in bale.texts(ADMIN) if "پشتیبانی می‌خواهد" in t]


def test_the_admin_gets_who_and_what_happened_and_the_customer_hears_that_it_arrived(env):
    bot, bale, ai, db = paying(env)
    ai.flaw_list = [["body"], ["body"]]
    try_on(bot)
    assert "support" in choices(bale)  # under the message about the failed picture
    bot.handle({"callback_query": {"id": "q", "from": {"id": 1, "first_name": "سارا", "username": "sara"},
                                   "data": "support"}})
    text = requests(bale)[0]
    for part in ("سارا", "@sara", "989120000001", "quality: body", texts.fa(db.user(1)["balance"]), "آخرین پرداخت"):
        assert part in text
    assert bale.texts(1)[-1] == texts.support_told(True)
    press(bot, ADMIN, "adm:show:1")
    assert "adm:block:1" in choices(bale, ADMIN) and not db.user(1)["blocked"]


def test_it_works_before_registration_and_when_blocked(env):
    bot, bale, ai, db = env
    accept(bot, 1)
    say(bot, 1, "سلام")
    assert texts.M_SUPPORT in str(bale.markups[-1][1])  # next to the phone button
    say(bot, 1, texts.M_SUPPORT)
    assert len(requests(bale)) == 1 and bale.texts(1)[-1] == texts.support_told(False)
    consent(bot, 2)
    db.set_blocked(2, True)
    say(bot, 2, "/wallet")
    assert choices(bale, 2) == ["support"]
    press(bot, 2, "support")
    assert len(requests(bale)) == 2


def test_many_taps_send_one_request_until_later(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot)
    for _ in range(3):
        say(bot, 1, texts.M_SUPPORT)
    assert len(requests(bale)) == 1 and bale.texts(1)[-1] == texts.SUPPORT_AGAIN
    later(monkeypatch, 700)
    say(bot, 1, texts.M_SUPPORT)
    assert len(requests(bale)) == 2


def test_a_request_that_did_not_arrive_is_not_called_sent_and_can_be_repeated(env):
    bot, bale, ai, db = env
    consent(bot)
    send = bale.send

    def down(chat, *args, **kw):
        if chat == ADMIN:
            raise MessengerError("sendMessage", 500, "down")
        return send(chat, *args, **kw)
    bale.send = down
    say(bot, 1, texts.M_SUPPORT)
    assert bale.texts(1)[-1] == texts.SUPPORT_FAILED
    bale.send = send
    say(bot, 1, texts.M_SUPPORT)
    assert len(requests(bale)) == 1 and bale.texts(1)[-1] == texts.support_told(True)


def test_a_payment_that_matches_nothing_shows_the_button(env):
    bot, bale, ai, db = env
    consent(bot)
    bot.handle({"message": msg(1, successful_payment={"invoice_payload": "x", "total_amount": 5,
                                                      "telegram_payment_charge_id": "c"})})
    assert bale.texts(1)[-1] == texts.PAYMENT_PROBLEM and choices(bale) == ["support"]
