import sqlite3

from bepoosh.db import DB
from bepoosh.db.schema import SCHEMA
from helpers import ADMIN, accept, consent, msg, paid, share_phone, top_up, try_on

OWNER = 50


def make_shop(bot, code="myshop"):
    bot.handle({"message": msg(ADMIN, f"/newshop {code} {OWNER} My Shop")})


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
    bot.handle({"message": msg(1, f"/newshop evil 1 x")})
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
        bot.handle({"message": msg(1, photo=garment)})
    assert db.shop_report("myshop")["earned"] == earned
    assert db.stats()["commission_due_toman"] == earned
    bot.handle({"message": msg(ADMIN, f"/payout myshop {earned + 1}")})
    assert db.shop_report("myshop")["paid"] == 0
    bot.handle({"message": msg(ADMIN, f"/payout myshop {earned}")})
    assert db.shop_report("myshop")["due"] == 0


def test_old_users_owner_and_reused_phone_are_not_referrals(env):
    bot, bale, ai, db = env
    make_shop(bot)
    consent(bot, 1)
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
    bot.handle({"message": msg(OWNER, "/start")})
    buy_plan(bot, bale)
    assert db.shop("myshop")["quota"] == 100 and db.user(OWNER)["balance"] == 0
    assert db.stats()["plans_toman"] == 2_000_000 and db.stats()["topups_toman"] == 0
    arrive(bot, 1)
    try_on(bot)
    for garment in ("g2", "g1"):
        bot.handle({"message": msg(1, photo=garment)})
    assert db.shop("myshop")["quota"] == 97 and db.user(1)["free"] == 2  # own free try untouched
    bot.handle({"message": msg(1, photo="g2")})  # over the per-customer limit: own free try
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
