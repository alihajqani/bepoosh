"""What is left, what the person sees and what they can do next when something goes wrong halfway."""
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone

import pytest
import requests

from bepoosh import db as db_module
from bepoosh import texts
from bepoosh.ai import Cost, Provider, ProviderError, TryOn, Verdict
from bepoosh.bale import BaleError
from bepoosh.config import load
from conftest import jpeg, msg
from test_bot import consent, top_up, try_on
from test_db import paid, ready, reserve
from test_menu import press

ADMIN = 999


class Stop(BaseException):
    """Ends the endless loop, like a killed process: nothing in the bot may catch it."""


def run_batches(bot, *batches):
    left = list(batches)

    def updates(offset):
        if not left:
            raise Stop
        return left.pop(0)

    bot.bale.updates = updates
    with pytest.raises(Stop):
        bot.run()


def payment(bot, user=1, charge="c1"):
    """A top-up the user has already paid for: the update Bale sends us."""
    bot.handle({"callback_query": {"id": "q", "from": {"id": user}, "data": "topup:0"}})
    params = bot.bale.calls[-1][1]
    return {"update_id": 7, "message": msg(user, successful_payment={
        "invoice_payload": params["payload"], "total_amount": params["prices"][0]["amount"],
        "telegram_payment_charge_id": charge})}


def fail(times, error, real):
    calls = []

    def flaky(*args, **kw):
        calls.append(args)
        if len(calls) <= times:
            raise error
        return real(*args, **kw)
    return flaky


# ---- a paid top-up is never lost silently

def test_payment_survives_a_passing_database_error(env, monkeypatch):
    bot, bale, ai, db = env
    monkeypatch.setattr("time.sleep", lambda s: None)
    consent(bot)
    update = payment(bot)
    db.pay = fail(1, sqlite3.OperationalError("database is locked"), db.pay)
    run_batches(bot, [update])
    assert db.user(1)["balance"] == 50_000 and not bale.texts(ADMIN)


def test_payment_that_cannot_be_recorded_reaches_admin_and_user(env, monkeypatch):
    bot, bale, ai, db = env
    monkeypatch.setattr("time.sleep", lambda s: None)
    consent(bot)
    update = payment(bot, charge="lost-1")
    db.pay = fail(99, sqlite3.OperationalError("disk full"), db.pay)
    run_batches(bot, [update])
    assert "lost-1" in bale.texts(ADMIN)[-1] and "check the balance" in bale.texts(ADMIN)[-1]
    assert bale.texts(1)[-1] == texts.payment_problem("")
    assert "ثبت شد" not in texts.payment_problem("")  # it was not recorded: do not say it was


def test_every_payment_problem_alerts_even_within_the_hour(env):
    bot, bale, ai, db = env
    for user in (1, 2):
        bot.on_paid(user, {"invoice_payload": "x", "total_amount": 5, "telegram_payment_charge_id": f"c{user}"})
    bot.on_paid(3, {"invoice_payload": "x", "total_amount": 5})  # no charge id at all
    assert len(bale.texts(ADMIN)) == 3
    assert bale.texts(3)[-1] == texts.payment_problem("")


def test_refused_checkout_does_not_claim_the_money_was_taken(env):
    bot, bale, ai, db = env
    query = {"id": "x", "from": {"id": 1}, "invoice_payload": "old", "total_amount": 1}
    bot.on_pre_checkout(query)
    assert bale.calls[-1][1]["error_message"] == texts.CHECKOUT_REFUSED
    db.set_blocked(1, True)
    bot.on_pre_checkout(query)
    assert bale.calls[-1][1]["error_message"] == texts.BLOCKED


# ---- the update loop

def test_offset_is_saved_after_each_update_not_after_the_batch(env):
    bot, bale, ai, db = env
    real = bot.handle

    def killed_on_second(update):
        if update["update_id"] == 2:
            raise Stop
        real(update)

    bot.handle = killed_on_second
    run_batches(bot, [{"update_id": 1, "message": msg(1, "/id")}, {"update_id": 2, "message": msg(1, "/id")}])
    assert db.offset() == 2  # update 1 will not be replayed


def test_a_failed_tap_is_answered(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.call = fail(99, BaleError("sendInvoice", 400, "bad"), bale.call)
    run_batches(bot, [{"update_id": 1, "callback_query": {"id": "q", "from": {"id": 1}, "data": "topup:0"}}])
    assert bale.texts(1)[-1] == texts.ERROR


def test_invoice_with_unknown_outcome_is_not_called_a_failure(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.call = fail(99, BaleError("sendInvoice", 0, "ReadTimeout", unknown=True), bale.call)
    run_batches(bot, [{"update_id": 1, "callback_query": {"id": "q", "from": {"id": 1}, "data": "topup:0"}}])
    assert bale.texts(1)[-1] == texts.INVOICE_UNSURE


def test_waiting_payments_are_answered_before_everything_else(env):
    bot, bale, ai, db = env
    order, handle = [], bot.handle
    bot.handle = lambda update: (order.append((update["update_id"], db.offset())), handle(update))
    checkout = {"id": "x", "from": {"id": 1}, "invoice_payload": "p", "total_amount": 1}
    run_batches(bot, [{"update_id": 1, "message": msg(1, "/id")}, {"update_id": 2, "message": msg(1, "/id")},
                      {"update_id": 3, "pre_checkout_query": checkout}])
    assert [i for i, _ in order] == [3, 1, 2]  # Bale cancels a payment that waits 10 seconds
    assert order[1][1] is None and db.offset() == 4  # the skipped messages are not marked as done early


def test_checkout_answer_does_not_outlive_the_ten_seconds(env):
    bot, bale, ai, db = env
    bot.on_pre_checkout({"id": "x", "from": {"id": 1}, "invoice_payload": "p", "total_amount": 1})
    params = bale.calls[-1][1]
    assert (params["retries"] + 1) * params["timeout"] + 2 * params["retries"] <= 10


def test_a_failed_update_in_a_group_stays_silent(env):
    bot, bale, ai, db = env
    bot.handle = fail(99, RuntimeError("x"), bot.handle)
    group = msg(1, "/start")
    group["chat"] = {"type": "group", "id": -5}
    run_batches(bot, [{"update_id": 1, "message": group}])
    assert not bale.sent


def test_failing_housekeeping_does_not_stop_the_bot(env):
    bot, bale, ai, db = env
    db.forget_old_photos = fail(99, sqlite3.OperationalError("locked"), None)
    run_batches(bot, [], [{"update_id": 1, "message": msg(1, "/id")}])
    assert bale.texts(1) == ["1"]


# ---- money adds up

def test_wallets_add_up_through_every_kind_of_movement(env):
    bot, bale, ai, db = env
    consent(bot)
    top_up(bot, db)
    db.grant(1, toman=25_000)
    try_on(bot)  # free
    for garment in ("g2", "g1"):  # free, then paid
        bot.handle({"message": msg(1, photo=garment)})
    bale.photo_error = BaleError("sendPhoto", 500, "boom")
    bot.handle({"message": msg(1, photo="g2")})  # refunded
    assert db.unbalanced() == []
    assert db.reserve(1, 50, 30, 25_000)[0] and db.unbalanced() == []  # still running: already charged


def test_wallet_that_does_not_add_up_alerts_admin_once(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot)
    db._conn.execute("UPDATE users SET balance=7000 WHERE id=1")
    assert db.unbalanced() == [1]
    bot.housekeeping()
    monkeypatch.setattr("bepoosh.bot.time.time", lambda t=__import__("time").time() + 90_000: t)
    bot.housekeeping()  # a day later, the same wallet: nothing new to say
    assert len([t for t in bale.texts(ADMIN) if "wallet" in t]) == 1


def test_unknown_provider_cost_alerts_admin(env):
    bot, bale, ai, db = env
    ai.verdict, ai.result = Verdict(), TryOn(b"R", Cost())
    consent(bot)
    try_on(bot)
    assert any("estimated_cost" in t for t in bale.texts(ADMIN))


def test_image_timeout_is_not_sent_twice_but_the_cheap_check_is():
    class Slow:
        calls = 0

        def post(self, *a, **kw):
            self.calls += 1
            raise requests.ReadTimeout()

    for method, calls in (("try_on", 1), ("check", 2)):
        http = Slow()
        provider = Provider("K", "http://x", "m", "v", session=http)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("time.sleep", lambda s: None)
            with pytest.raises(ProviderError) as e:
                getattr(provider, method)(jpeg(), jpeg())
        assert e.value.kind == "busy" and http.calls == calls, method


@pytest.mark.parametrize("name, value", [
    ("PRICE_TOMAN", "0"), ("PRICE_TOMAN", "-5"), ("COMMISSION_PERCENT", "101"), ("COMMISSION_PERCENT", "-1"),
    ("WORKERS", "0"), ("FREE_TRIALS", "-1"), ("AVALAI_RPM", "-1")])
def test_impossible_settings_are_refused_by_name(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        load(str(tmp_path / "none"))


# ---- what the person sees

def test_wrong_or_late_shop_code_is_answered(env):
    bot, bale, ai, db = env
    db.add_shop("myshop", 50, "My Shop")
    consent(bot)
    bot.handle({"message": msg(1, "/code nosuch")})
    assert bale.texts(1)[-1] == texts.CODE_UNKNOWN
    bot.handle({"message": msg(1, "/code myshop")})
    assert bale.texts(1)[-1] == texts.CODE_NOT_NEW


def test_provider_account_problem_does_not_ask_the_user_to_retry_in_moments(env):
    bot, bale, ai, db = env
    ai.error = ProviderError("account", "HTTP 402")
    consent(bot)
    try_on(bot)
    assert bale.texts(1)[-1] == texts.SERVICE_DOWN


def test_waiting_time_is_honest_when_others_are_ahead(env):
    bot, bale, ai, db = env  # AVALAI_RPM is 5 and a try-on makes up to 2 pictures
    consent(bot)
    try_on(bot)
    assert texts.WORKING in bale.texts(1)
    for user in range(2, 7):  # five others are being served
        ready(db, user)
        assert reserve(db, user)[0]
    bot.handle({"message": msg(1, photo="g2")})
    assert texts.working(3) in bale.texts(1) and "۳ دقیقه" in texts.working(3)


def test_old_job_does_not_erase_a_newer_photo(env):
    bot, bale, ai, db = env
    consent(bot)
    for verdict, files in ((Verdict("multiple", "ok"), ("p1", "g1")), (Verdict(), ("gone", "g1"))):
        ai.verdict = verdict
        db.set_person(1, "new")
        job, _ = reserve(db, 1)
        bot.run_job(job, 1, *files)
        assert db.user(1)["person_file"] == "new"


def test_daily_limits_start_again_at_midnight_in_tehran(db, monkeypatch):
    clock = [datetime(2026, 12, 23, 20, 25, tzinfo=timezone.utc).timestamp()]  # 23:55 in Tehran
    monkeypatch.setattr(db_module.time, "time", lambda: clock[0])
    ready(db)
    paid(db, 1, 100_000)
    db.finish(reserve(db, 1, attempts=1)[0], "done")
    assert reserve(db, 1, attempts=1) == (None, "too_many")
    assert db.stats()["done_today"] == 1
    clock[0] += 10 * 60  # 00:05, the next day there, as the message promised
    assert db.stats()["done_today"] == 0
    assert reserve(db, 1, attempts=1)[0]


# ---- trial top-ups: Bale lets only the bot's owner pay with a test token ----------------
def trial(env):
    bot, bale, _, db = env
    bot.cfg = replace(bot.cfg, test_topup=True)
    consent(bot, 5)
    bale.sent.clear()
    return bot, bale, db


def test_trial_topup_fills_the_wallet_without_an_invoice_and_says_so(env):
    bot, bale, db = trial(env)
    press(bot, 5, "topup:0")
    assert db.user(5)["balance"] == 50_000 and not db.unbalanced()
    assert not [m for m, _ in bale.calls if m == "sendInvoice"]
    assert len(bale.texts(5)) == 1 and texts.TEST_PAYMENT in bale.texts(5)[0]
    assert "پرداخت شما انجام شد" not in bale.texts(5)[0]  # nobody paid


def test_trial_plan_works_for_a_shop_owner_too(env):
    bot, bale, db = trial(env)
    db.add_shop("mezon", 5, "Mezon")
    press(bot, 5, "plan:0:mezon")
    assert db.shop("mezon")["quota"] == bot.cfg.shop_plans[0][0]
    assert texts.TEST_PAYMENT in bale.texts(5)[-1]


@pytest.mark.parametrize("token", ["", "real-token"])
def test_trial_topup_cannot_be_on_with_a_real_wallet(tmp_path, monkeypatch, token):
    monkeypatch.delenv("BALE_WALLET_TOKEN", raising=False)
    monkeypatch.delenv("TEST_TOPUP", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"BALE_WALLET_TOKEN={token}\nTEST_TOPUP=1\n")
    with pytest.raises(ValueError, match="TEST_TOPUP"):
        load(str(env_file))
    env_file.write_text("BALE_WALLET_TOKEN=WALLET-TEST-1\nTEST_TOPUP=1\n")
    assert load(str(env_file)).test_topup
