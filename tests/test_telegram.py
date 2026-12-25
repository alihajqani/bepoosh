"""Bale and Telegram side by side: one wallet per phone number, referral on both, neither can hurt the other."""
import sqlite3
import threading

import pytest

from bepoosh import config, texts
from bepoosh.accounts import BALE, TELEGRAM, account_id, platform_of, raw_id
from bepoosh.bot import Bot, run_all
from bepoosh.bot.signup import iran_mobile
from bepoosh.config import Config
from bepoosh.db import DB
from bepoosh.messenger import Hub, MessengerError
from helpers import (ADMIN, add_shop, FakeMessenger, Stop, accept, inline, msg, photo, press, send_item, send_me, share_phone,
                     top_up, try_on)

PHONE = "+98 912 345 6789"
TG_ADMIN = 888


def tg(raw):
    return account_id(TELEGRAM, raw)


@pytest.fixture
def both(cfg, db, env):
    """The Bale bot from `env` and a Telegram bot on the same database and hub."""
    _, _, ai, _ = env
    hub, bots = Hub(), []
    settings = Config(**{**cfg.__dict__, "telegram_token": "T", "telegram_admin_id": TG_ADMIN})
    for platform, own in ((BALE, settings), (TELEGRAM, config.for_telegram(settings))):
        client = FakeMessenger()
        client.files = {"p1": photo(), "g1": photo(color="blue"), "g2": photo(color="green")}
        bot = Bot(own, client, db, ai, f"bepoosh_{platform}", platform, hub)
        inline(bot)
        bots.append(bot)
    return bots[0], bots[1], db


def join(bot, user, number=PHONE):
    accept(bot, user)
    share_phone(bot, user, number)


# ---- ids and phone formats

def test_the_same_number_on_two_messengers_is_two_accounts():
    assert account_id(BALE, 5) == 5 and tg(5) != 5
    assert (platform_of(5), platform_of(tg(5))) == (BALE, TELEGRAM)
    assert raw_id(5) == raw_id(tg(5)) == 5


def test_every_form_of_a_phone_number_is_the_same_phone():
    for form in ("+989123456789", "989123456789", 989123456789, "00989123456789", "09123456789", "+98 912 345 6789"):
        assert iran_mobile(str(form)) == "989123456789", form


def test_same_raw_id_on_both_messengers_stays_two_people(both):
    bale, telegram, db = both
    join(bale, 5, "09120000001")
    join(telegram, 5, "09120000002")
    top_up(bale, db, 5)
    assert db.user(5)["balance"] == 50_000 and db.user(tg(5))["balance"] == 0


# ---- one wallet per phone

@pytest.mark.parametrize("first_form, second_form", [("+989123456789", "989123456789"), ("09123456789", "+98 912 345 6789")])
def test_top_up_on_bale_is_spent_on_telegram(both, first_form, second_form):
    bale, telegram, db = both
    join(bale, 1, first_form)
    top_up(bale, db, 1)
    join(telegram, 70, second_form)
    assert db.user(tg(70))["balance"] == 50_000 and db.user(tg(70))["free"] == 2  # no second set of free tries
    try_on(telegram, 70)
    send_item(telegram, "g2", 70)
    send_item(telegram, "g1", 70)  # free tries are used: this one is paid
    assert len(telegram.api.photos) == 3 and not bale.api.photos
    assert db.user(1)["balance"] == db.user(tg(70))["balance"] == 25_000
    assert db.unbalanced() == []


def test_bale_after_telegram_works_too(both):
    bale, telegram, db = both
    join(telegram, 70)
    join(bale, 1)
    top_up(bale, db, 1)
    assert db.user(tg(70))["balance"] == 50_000 and db.user(1)["free"] == 2
    assert db.unbalanced() == []


def test_what_an_account_had_before_its_phone_moves_along(both):
    bale, telegram, db = both
    join(bale, 1)
    accept(telegram, 70)
    db.grant(tg(70), free=1, toman=25_000)
    share_phone(telegram, 70, PHONE)
    assert (db.user(1)["free"], db.user(1)["balance"]) == (3, 25_000)
    assert db.unbalanced() == []


def test_payment_and_block_from_before_the_phone_move_along(both):
    bale, telegram, db = both
    join(telegram, 70)
    accept(bale, 1)
    top_up(bale, db, 1)  # an invoice button also works before the phone is shared
    db.set_blocked(1, True)
    db.verify_phone(1, "989123456789")
    user = db.user(tg(70))
    assert (user["balance"], user["blocked"]) == (50_000, 1) and db.unbalanced() == []


def test_photos_and_terms_belong_to_one_messenger(both):
    bale, telegram, db = both
    join(bale, 1)
    send_me(bale, "p1")
    telegram.handle({"message": msg(70, "/start")})
    assert db.user(tg(70))["consent_at"] is None
    join(telegram, 70)
    assert db.user(tg(70))["person_file"] is None  # a Bale file id means nothing to Telegram
    send_item(telegram, "g1", 70)
    telegram.handle({"message": msg(70, "/delete")})
    assert db.user(1)["person_file"] == "p1"


def test_one_running_job_per_wallet_not_per_messenger(both):
    bale, telegram, db = both
    join(bale, 1)
    join(telegram, 70)
    assert db.reserve(1, 50, 30, 25_000)[0]
    assert db.reserve(tg(70), 50, 30, 25_000) == (None, "busy")


def test_blocking_covers_both_messengers(both):
    bale, telegram, db = both
    join(bale, 1)
    db.set_blocked(1, True)
    join(telegram, 70)
    assert telegram.api.texts(tg(70))[-1] == texts.BLOCKED
    telegram.handle({"message": msg(70, "/wallet")})
    assert telegram.api.texts(tg(70))[-1] == texts.BLOCKED


# ---- the phone must be proven

def test_a_number_that_is_not_proven_never_opens_a_wallet(both):
    bale, telegram, db = both
    join(bale, 1)
    top_up(bale, db, 1)
    accept(telegram, 66)
    share_phone(telegram, 66, PHONE, owner=None)  # a typed contact card: nobody vouches for it
    share_phone(telegram, 66, PHONE, owner=12)
    for old in ({"forward_origin": {"type": "user"}}, {"forward_date": 1}):  # own card from before a number change
        telegram.handle({"message": msg(66, contact={"phone_number": PHONE, "user_id": 66}, **old)})
    assert db.user(tg(66))["phone"] is None and db.user(tg(66))["balance"] == 0
    accept(bale, 67)
    share_phone(bale, 67, "09120000009", owner=None)
    assert db.user(67)["phone"] is None
    assert any("user_id" in t for t in bale.api.texts(ADMIN))  # if Bale never sends it, the admin hears at once


def test_the_other_account_is_told_when_a_new_one_joins_the_wallet(both):
    bale, telegram, db = both
    join(bale, 1)
    assert texts.account_joined(tg(70)) not in bale.api.texts(1)
    join(telegram, 70)
    assert bale.api.texts(1)[-1] == texts.account_joined(tg(70)) and "تلگرام" in bale.api.texts(1)[-1]


# ---- referral

def test_shop_link_exists_for_both_and_telegram_arrivals_earn_commission(both):
    bale, telegram, db = both
    bale.handle({"message": msg(ADMIN, "/newshop myshop 09120000050 My Shop")})
    reply = bale.api.texts(ADMIN)[-1]
    assert "https://ble.ir/bepoosh_bale?start=myshop" in reply
    assert "https://t.me/bepoosh_telegram?start=myshop" in reply
    telegram.handle({"message": msg(70, "/start myshop")})
    join(telegram, 70)
    join(bale, 1)  # the same person comes to Bale to pay
    top_up(bale, db, 1)
    assert db.shop_report("myshop") == {"users": 1, "sponsored": 0, "earned": 10_000, "paid": 0, "due": 10_000}


def test_a_known_customer_is_not_new_again_on_the_other_messenger(both):
    bale, telegram, db = both
    add_shop(db, "first", 50, "First")
    add_shop(db, "second", 51, "Second")
    join(bale, 1)  # came alone
    telegram.handle({"message": msg(70, "/start first")})
    join(telegram, 70)
    assert db.user(1)["ref"] is None
    bale.handle({"message": msg(2, "/start first")})
    join(bale, 2, "09120000002")
    telegram.handle({"message": msg(72, "/start second")})
    join(telegram, 72, "09120000002")
    assert db.user(tg(72))["ref"] == "first"  # the first link still wins


def test_owner_has_the_shop_on_both_and_earns_nothing_from_own_link(both):
    bale, telegram, db = both
    add_shop(db, "myshop", 50, "My Shop")
    telegram.handle({"message": msg(70, "/start myshop")})  # the owner tries the link before Bale knows them
    join(telegram, 70)
    join(bale, 50)
    top_up(bale, db, 50)
    assert db.shop_report("myshop")["earned"] == 0
    assert [s["code"] for s in db.shops(tg(70))] == [s["code"] for s in db.shops(50)] == ["myshop"]


def test_owning_a_shop_ends_the_owners_own_referral(both):
    bale, telegram, db = both
    db.add_shop("mine", "989123456789", "Mine")
    telegram.handle({"message": msg(70, "/start mine")})
    assert db.user(tg(70))["ref"] == "mine"
    join(telegram, 70)  # proves the number on Telegram
    assert db.user(tg(70))["ref"] is None and db.shop("mine")["owner_id"] == db.user(tg(70))["id"]
    join(bale, 1)
    assert [s["code"] for s in db.shops(1)] == ["mine"]


def test_a_number_known_on_the_other_messenger_gets_the_shop(both):
    bale, telegram, db = both
    db.add_shop("mine", "989123456789", "Mine")
    db._conn.execute("INSERT INTO phones VALUES('989123456789', 1, 0)")  # known, but the shop was left without owner
    db.user(1)
    join(telegram, 70)
    assert db.shop("mine")["owner_id"] == 1 and texts.shop_yours("Mine") in telegram.api.texts(tg(70))


def test_shop_plan_limit_is_per_person_not_per_messenger(both):
    bale, telegram, db = both
    add_shop(db, "myshop", 50, "My Shop")
    db._conn.execute("UPDATE shops SET quota=100, expires_at=9e12")
    db._conn.execute("UPDATE shops SET expires_at=strftime('%s','now')+86400")
    bale.handle({"message": msg(1, "/start myshop")})
    join(bale, 1)
    join(telegram, 70)
    for account in (1, tg(70), 1):
        db.finish(db.reserve(account, 50, 30, 25_000)[0], "done")
    assert db.shop("myshop")["quota"] == 97 and not db.sponsored(1) and not db.sponsored(tg(70))


# ---- paying from Telegram

def test_telegram_wallet_points_to_bale_and_never_sends_an_invoice(both):
    bale, telegram, db = both
    join(telegram, 70)
    telegram.handle({"message": msg(70, "/wallet")})
    button = telegram.api.sent[-1][2][0][0]
    assert button["url"] == "https://ble.ir/bepoosh_bale" and "بله" in telegram.api.texts(tg(70))[-1]
    telegram.handle({"callback_query": {"id": "q", "from": {"id": 70}, "data": "topup:0"}})
    add_shop(db, "myshop", tg(70), "My Shop")
    telegram.handle({"message": msg(70, "/shop")})
    assert "https://ble.ir/bepoosh_bale" in str(telegram.api.sent[-1][2])
    telegram.handle({"callback_query": {"id": "q", "from": {"id": 70}, "data": "plan:0:myshop"}})
    assert "sendInvoice" not in [c[0] for c in telegram.api.calls]


# ---- admin

def test_admin_rights_do_not_cross_messengers(both):
    bale, telegram, db = both
    join(telegram, ADMIN, "09120000003")  # the Bale admin's id, but on Telegram it is a stranger
    telegram.handle({"callback_query": {"id": "q", "from": {"id": ADMIN}, "data": f"adm:money:{tg(ADMIN)}"}})
    assert db.user(tg(ADMIN))["balance"] == 0
    telegram.handle({"callback_query": {"id": "q", "from": {"id": TG_ADMIN}, "data": f"adm:money:{tg(ADMIN)}"}})
    assert db.user(tg(ADMIN))["balance"] == 25_000


def test_admin_card_shows_both_accounts_and_a_phone_beats_a_lookalike_id(both):
    bale, telegram, db = both
    join(bale, 1, "09120000001")
    join(telegram, 70, "09120000001")
    join(bale, 9120000001, "09120000002")  # an id that reads like the first person's phone
    bale.handle({"callback_query": {"id": "q", "from": {"id": ADMIN}, "data": "adm:find"}})
    bale.handle({"message": msg(ADMIN, "09120000001")})
    card = bale.api.texts(ADMIN)[-1]
    assert "بله 1" in card and "تلگرام 70" in card and "adm:free:1'" in str(bale.api.sent[-1][2])


def test_alerts_reach_the_admin_on_both_once(both):
    bale, telegram, db = both
    bale.alert("k", "trouble")
    telegram.alert("k", "trouble")
    assert len(bale.api.texts(ADMIN)) == len(telegram.api.texts(tg(TG_ADMIN))) == 1


def test_new_shop_from_a_telegram_forward(both):
    bale, telegram, db = both
    press = {"callback_query": {"id": "q", "from": {"id": TG_ADMIN}, "data": "adm:newshop"}}
    seller = {"id": 77, "first_name": "مزون"}
    telegram.handle(press)
    telegram.handle({"message": msg(TG_ADMIN, "x", forward_origin={"type": "hidden_user", "sender_user_name": "x"})})
    assert not db.shops()
    telegram.handle({"message": msg(TG_ADMIN, "x", forward_origin={"type": "user", "sender_user": seller})})
    telegram.handle({"message": msg(TG_ADMIN, "09120000077")})
    assert db.shop("shop1")["owner_phone"] == "989120000077" and db.shop("shop1")["owner_id"] == 0
    join(telegram, 77, "09120000077")
    assert db.shop("shop1")["owner_id"] == tg(77)


# ---- running together

def test_each_messenger_keeps_its_own_offset(db):
    db.set_offset(10)
    db.set_offset(500, TELEGRAM)
    assert (db.offset(), db.offset(TELEGRAM)) == (10, 500)


def test_telegram_updates_do_not_move_the_bale_offset(both):
    bale, telegram, db = both
    db.set_offset(10)
    batches = [[{"update_id": 499, "message": msg(70, "/id")}]]

    def updates(offset):
        if not batches:
            raise Stop
        return batches.pop()

    telegram.api.updates = updates
    with pytest.raises(Stop):
        run_all([telegram])
    assert (db.offset(), db.offset(TELEGRAM)) == (10, 500)
    assert telegram.api.texts(tg(70)) == ["70"]  # /id shows the plain Telegram id


def test_interrupted_jobs_are_refunded_once_and_told_on_the_right_messenger(both):
    bale, telegram, db = both
    join(telegram, 70)
    db.reserve(tg(70), 50, 30, 25_000)
    done = threading.Event()

    def telegram_updates(offset):
        done.set()
        threading.Event().wait(5)
        return []

    def bale_updates(offset):
        assert done.wait(5)
        raise Stop

    telegram.api.updates, bale.api.updates = telegram_updates, bale_updates
    with pytest.raises(Stop):
        run_all([bale, telegram])
    assert telegram.api.texts(tg(70)).count(texts.RESTARTED) == 1 and texts.RESTARTED not in bale.api.texts()
    assert db.user(tg(70))["free"] == 2


def test_telegram_being_unreachable_does_not_stop_bale(both, monkeypatch):
    bale, telegram, db = both
    monkeypatch.setattr("time.sleep", lambda s: threading.Event().wait(0.001))
    told = threading.Event()

    def down(offset):
        raise MessengerError("getUpdates", 0, "ConnectTimeout")

    real = bale.api.send
    bale.api.send = lambda account, *a, **kw: (real(account, *a, **kw), account == ADMIN and told.set())
    batches = [[{"update_id": 1, "message": msg(1, "/id")}]]

    def bale_updates(offset):
        if batches:
            return batches.pop()
        assert told.wait(5)
        raise Stop

    telegram.api.updates, bale.api.updates = down, bale_updates
    with pytest.raises(Stop):
        run_all([bale, telegram])
    assert bale.api.texts(1) == ["1"]
    assert "telegram" in bale.api.texts(ADMIN)[0]  # the admin hears about it on the one that works


def test_name_is_asked_until_the_messenger_answers(both, monkeypatch):
    bale, _, db = both
    monkeypatch.setattr("time.sleep", lambda s: None)
    bale.hub.names.pop(BALE)
    answers = [MessengerError("getMe", 0, "x"), {"username": "real_name"}]

    def call(method, **params):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def stop(offset):
        raise Stop

    bale.api.call, bale.api.updates = call, stop
    with pytest.raises(Stop):
        run_all([bale])
    assert "https://ble.ir/real_name?start=c" in bale.hub.links("c")


def test_telegram_settings(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_TOKEN=t\nTELEGRAM_ADMIN_ID=7\nADMIN_ID=9\nBALE_WALLET_TOKEN=w\n")
    cfg = config.load(str(env))
    own = config.for_telegram(cfg)
    assert (own.admin_id, own.wallet_token) == (tg(7), "")
    assert (cfg.admin_id, cfg.wallet_token) == (9, "w")


# ---- existing data

def test_existing_bale_users_keep_everything_and_can_add_telegram(tmp_path, both):
    path = str(tmp_path / "old.sqlite3")
    old = sqlite3.connect(path)  # the tables exactly as version 27b8dce made them
    old.executescript("""
        CREATE TABLE users(id INTEGER PRIMARY KEY, created_at REAL NOT NULL, consent_at REAL, phone TEXT, phone_at REAL,
          person_file TEXT, person_at REAL, free INTEGER NOT NULL DEFAULT 0, balance INTEGER NOT NULL DEFAULT 0,
          ref TEXT, ref_at REAL, blocked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE phones(phone TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL);
        INSERT INTO users VALUES(1, 5, 6, '989123456789', 7, 'file', 9e12, 1, 30000, 'shopx', 8, 0);
        INSERT INTO phones VALUES('989123456789', 1, 7);""")
    old.commit()
    old.close()
    for _ in range(2):  # starting twice changes nothing
        db = DB(path)
        user = db.user(1)
        assert (user["consent_at"], user["person_file"], user["free"], user["balance"], user["ref"]) == (
            6, "file", 1, 30_000, "shopx")
    db.user(tg(70))
    assert db.verify_phone(tg(70), "989123456789") == 0
    assert (db.user(tg(70))["balance"], db.user(tg(70))["id"]) == (30_000, 1)


def test_a_request_for_support_reaches_the_admin_on_both_messengers(both):
    bale, telegram, db = both
    join(telegram, 70)
    telegram.handle({"message": msg(70, texts.M_SUPPORT)})
    for messenger, admin in ((bale.api, ADMIN), (telegram.api, tg(TG_ADMIN))):
        assert "پشتیبانی می‌خواهد" in messenger.texts(admin)[-1]
    telegram.handle({"callback_query": {"id": "q", "from": {"id": TG_ADMIN}, "data": f"adm:show:{tg(70)}"}})
    assert f"adm:block:{tg(70)}" in str(telegram.api.sent[-1][2])
