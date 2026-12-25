import sqlite3

import pytest

from bepoosh import texts
from bepoosh.bot.admin import parse_shop
from bepoosh.db import DB
from bepoosh.db.schema import SCHEMA
from helpers import ADMIN, accept, consent, msg, paid, send_item, share_phone, top_up, try_on

OWNER = 50


def make_shop(bot, code="myshop"):
    bot.handle({"message": msg(ADMIN, f"/newshop {code} 09120000050 My Shop")})


def arrive(bot, user, code="myshop"):
    bot.handle({"message": msg(user, f"/start {code}")})
    consent(bot, user)


def buy_plan(bot, bale, charge="p1"):
    bot.handle({"callback_query": {"id": "q", "from": {"id": OWNER}, "data": "plan:0:myshop"}})
    params = bale.calls[-1][1]
    paid = {"successful_payment": {"invoice_payload": params["payload"], "total_amount": params["prices"][0]["amount"],
                                   "telegram_payment_charge_id": charge}}
    bot.handle({"message": msg(OWNER, **paid)})


def test_only_admin_makes_shops(env):
    bot, bale, ai, db = env
    bot.handle({"message": msg(1, f"/newshop evil 09120000001 x")})
    assert db.shop("evil") is None
    make_shop(bot)
    assert db.shop("myshop")["name"] == "My Shop" and "?start=myshop" in bale.texts(ADMIN)[-1]


def test_commission_on_top_up_not_on_spending_and_payout_capped(env):
    bot, bale, ai, db = env
    make_shop(bot)
    arrive(bot, 1)
    try_on(bot)
    assert db.shop_report("myshop")["earned"] == 0
    top_up(bot, db, 1)
    earned = db.user(1)["balance"] * 20 // 100  # credited at once, before anything is spent
    assert earned > 0 and db.shop_report("myshop") == {
        "users": 1, "sponsored": 0, "earned": earned, "paid": 0, "due": earned}
    for garment in ("g2", "g1", "g2"):  # two free tries, then one paid
        send_item(bot, garment)
    assert db.shop_report("myshop")["earned"] == earned
    assert db.stats()["commission_due_toman"] == earned
    bot.handle({"message": msg(ADMIN, f"/payout myshop {earned + 1}")})
    assert db.shop_report("myshop")["paid"] == 0
    bot.handle({"message": msg(ADMIN, f"/payout myshop {earned}")})
    assert db.shop_report("myshop")["due"] == 0


def test_opening_the_link_first_does_not_make_anyone_the_owner(env):
    """The owner is whoever proves the number, however late they come. Until 2026-12-25 the first click was enough."""
    bot, bale, ai, db = env
    make_shop(bot)
    arrive(bot, 1)
    bot.handle({"message": msg(2, "/start claim-myshop")})
    consent(bot, 2)
    assert db.shop("myshop")["owner_id"] == 0 and db.user(1)["ref"] == "myshop"
    assert texts.M_SHOP not in str(bot.keyboard(1))
    arrive(bot, OWNER)  # through their own link
    assert db.shop("myshop")["owner_id"] == OWNER and db.user(OWNER)["ref"] is None
    assert texts.M_SHOP in str(bot.keyboard(OWNER)) and texts.shop_yours("My Shop") in bale.texts(OWNER)
    top_up(bot, db, 1)
    assert db.shop_report("myshop")["earned"] > 0  # customers from before the owner registered count


def test_a_number_that_is_only_claimed_gets_no_shop(env):
    bot, bale, ai, db = env
    make_shop(bot)
    accept(bot, 3)
    for owner in (None, 50):  # a typed contact card with the seller's number, or somebody else's card
        share_phone(bot, 3, "09120000050", owner=owner)
    assert db.shop("myshop")["owner_id"] == 0


def test_a_registered_seller_owns_the_shop_at_once_and_hears_of_it(env):
    bot, bale, ai, db = env
    consent(bot, OWNER)
    make_shop(bot)
    assert db.shop("myshop")["owner_id"] == OWNER and bale.texts(OWNER)[-1] == texts.shop_yours("My Shop")
    make_shop(bot, "other")  # one shop per number
    assert db.shop("other") is None and "?start=myshop" in bale.texts(ADMIN)[-1]


def test_the_number_is_never_in_the_link(env):
    bot, bale, ai, db = env
    bot.handle({"message": msg(ADMIN, "/newshop 09120000050 مزون بهار")})
    link = bale.texts(ADMIN)[-1].splitlines()[-1]
    assert link.endswith("?start=shop1") and db.shop("shop1")["name"] == "مزون بهار"
    customer = [t for c, t, _ in bale.sent if c != ADMIN]
    assert not any("9120000050" in t for t in customer)


@pytest.mark.parametrize("text, shop", [
    ("09121234567 مزون بهار", ("", "989121234567", "مزون بهار")), ("Mezon1 ۰۹۱۲۱۲۳۴۵۶۷ x", ("mezon1", "989121234567", "x")),
    ("mezon1 123456789 x", None), ("09121234567", None), ("mezon1 x", None), ("", None),
    ("a9121234567 09121234567 x", None)])  # the number as the code
def test_what_the_admin_may_type(text, shop):
    assert parse_shop(text.split()) == shop


def test_old_users_owner_and_reused_phone_are_not_referrals(env):
    bot, bale, ai, db = env
    make_shop(bot)
    consent(bot, 1)
    consent(bot, OWNER)
    bot.handle({"message": msg(1, "/start myshop")})  # already a user
    bot.handle({"message": msg(OWNER, "/start myshop")})
    assert db.user(1)["ref"] is None and db.user(OWNER)["ref"] is None
    bot.handle({"message": msg(2, "/start myshop")})
    accept(bot, 2)
    share_phone(bot, 2, "09120000001")  # user 1's number on a second account
    assert db.user(2)["ref"] is None


def test_plan_pays_for_customers_up_to_the_limit_and_refunds_quota(env):
    bot, bale, ai, db = env
    make_shop(bot)
    consent(bot, OWNER)
    buy_plan(bot, bale)
    assert db.shop("myshop")["quota"] == 100 and db.user(OWNER)["balance"] == 0
    assert db.stats()["plans_toman"] == 2_000_000 and db.stats()["topups_toman"] == 0
    arrive(bot, 1)
    try_on(bot)
    for garment in ("g2", "g1"):
        send_item(bot, garment)
    assert db.shop("myshop")["quota"] == 97 and db.user(1)["free"] == 2  # own free try untouched
    send_item(bot, "g2")  # over the per-customer limit: own free try
    assert db.shop("myshop")["quota"] == 97 and db.user(1)["free"] == 1
    arrive(bot, 2)
    bale.photo_error = Exception("boom")
    try_on(bot, 2)
    assert db.shop("myshop")["quota"] == 97  # failed delivery gives the quota back


def test_only_the_owner_can_buy_a_plan_and_sees_the_panel(env):
    bot, bale, ai, db = env
    make_shop(bot)
    consent(bot, OWNER)
    bot.handle({"message": msg(OWNER, "/shop")})
    assert "plan:1:myshop" in str(bale.sent[-1][2])
    consent(bot, 1)
    before = len(bale.calls)
    bot.handle({"callback_query": {"id": "q", "from": {"id": 1}, "data": "plan:0:myshop"}})
    assert not [c for c in bale.calls[before:] if c[0] == "sendInvoice"]


def test_first_version_database_is_upgraded_without_losing_data(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    old = sqlite3.connect(path)
    old.executescript(SCHEMA)  # base tables as they were: the added columns are not in SCHEMA
    old.execute("INSERT INTO users(id, created_at, balance) VALUES(1, 0, 7000)")
    old.commit(); old.close()
    db = DB(path)
    assert db.user(1)["balance"] == 7000 and db.user(1)["ref"] is None
    db.new_order(1, 1000)
