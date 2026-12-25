from bepoosh import texts
from helpers import ADMIN, accept, consent, msg, press, say, send_me


def test_menu_has_bottom_and_inline_buttons_and_both_work(env):
    bot, bale, ai, db = env
    consent(bot)
    say(bot, 1, "/start")
    keyboard, inline = str(bale.markups[-2][1]), str(bale.sent[-1][2])
    assert texts.M_WALLET in keyboard and "cmd:/wallet" in inline
    assert texts.M_PANEL not in keyboard and "/delete" not in texts.HELP
    say(bot, 1, texts.M_WALLET)
    assert "topup:0" in str(bale.sent[-1][2])
    send_me(bot, "p1")
    press(bot, 1, "cmd:/delete")
    assert db.user(1)["person_file"] is None


def test_inline_button_does_not_skip_terms_or_phone(env):
    bot, bale, ai, db = env
    accept(bot)
    before = len(bale.sent)
    press(bot, 1, "cmd:/wallet")
    assert len(bale.sent) == before


def test_panel_is_admin_only(env):
    bot, bale, ai, db = env
    consent(bot, 1)
    say(bot, 1, texts.M_PANEL)
    assert "adm:" not in str(bale.sent[-1])
    press(bot, 1, "adm:money:1")
    press(bot, 1, "adm:newshop")
    say(bot, 1, "evil 09120000001 x")
    assert db.user(1)["balance"] == 0 and db.shop("evil") is None


def test_panel_shop_user_support_and_payout(env):
    bot, bale, ai, db = env
    consent(bot, ADMIN)
    say(bot, ADMIN, texts.M_PANEL)
    assert "adm:stats" in str(bale.sent[-1][2])
    press(bot, ADMIN, "adm:newshop")
    say(bot, ADMIN, "bad")  # asked again
    say(bot, ADMIN, "mezon1 09120000050 مزون بهار")
    assert db.shop("mezon1")["name"] == "مزون بهار"
    consent(bot, 1)
    press(bot, ADMIN, "adm:find")
    say(bot, ADMIN, "09120000001")
    assert "adm:free:1" in str(bale.sent[-1][2])
    press(bot, ADMIN, "adm:money:1")
    press(bot, ADMIN, "adm:free:1")
    assert (db.user(1)["balance"], db.user(1)["free"]) == (25_000, 3)
    press(bot, ADMIN, "adm:block:1")
    say(bot, 1, "/wallet")
    assert bale.texts(1)[-1] == texts.BLOCKED
    db._conn.execute("INSERT INTO jobs(user_id,kind,status,created_at,ref,commission) VALUES(1,'paid','done',0,'mezon1',5000)")
    press(bot, ADMIN, "adm:shops")
    press(bot, ADMIN, "adm:pay:mezon1")
    press(bot, ADMIN, "adm:paid:mezon1:5000")
    press(bot, ADMIN, "adm:paid:mezon1:5000")  # a second tap records nothing
    assert db.shop_report("mezon1")["paid"] == 5000
    press(bot, ADMIN, "adm:stats")
    assert "کاربران" in bale.texts(ADMIN)[-1]


def test_new_shop_from_a_forwarded_message(env):
    bot, bale, ai, db = env
    consent(bot, ADMIN)
    press(bot, ADMIN, "adm:newshop")
    bot.handle({"message": msg(ADMIN, "سلام", forward_date=1)})  # sender unknown: keep waiting
    seller = {"id": 77, "first_name": "مزون", "last_name": "بهار"}
    bot.handle({"message": msg(ADMIN, photo="p1", forward_from=seller, forward_date=1)})
    assert not db.shops() and bale.texts(ADMIN)[-1] == texts.ask_owner_phone("مزون بهار")  # no shop without a number
    say(bot, ADMIN, "نمی‌دانم")
    assert not db.shops() and bale.texts(ADMIN)[-1] == texts.ask_owner_phone("مزون بهار")
    say(bot, ADMIN, "۰۹۱۲ ۰۰۰ ۰۰۷۷")
    shop = db.shop("shop1")
    assert (shop["owner_id"], shop["owner_phone"], shop["name"]) == (0, "989120000077", "مزون بهار")
    assert "?start=shop1" in bale.texts(ADMIN)[-1] and db.user(ADMIN)["person_file"] is None
    consent(bot, 77)
    press(bot, ADMIN, "adm:newshop")
    bot.handle({"message": msg(ADMIN, forward_from=seller)})  # their number is known now, and they have a shop
    assert len(db.shops()) == 1 and db.shop("shop1")["owner_id"] == 77


def test_new_shop_from_a_contact_card(env):
    bot, bale, ai, db = env
    consent(bot, ADMIN)
    press(bot, ADMIN, "adm:newshop")
    bot.handle({"message": msg(ADMIN, contact={"phone_number": "+989120000077", "first_name": "بهار", "user_id": 5})})
    shop = db.shop("shop1")  # the card's user id proves nothing here: only the number counts
    assert (shop["owner_id"], shop["owner_phone"], shop["name"]) == (0, "989120000077", "بهار")


def test_forwarded_photo_outside_the_panel_is_still_a_photo(env):
    bot, bale, ai, db = env
    consent(bot, ADMIN)
    press(bot, ADMIN, "cmd:/me")
    bot.handle({"message": msg(ADMIN, photo="p1", forward_from={"id": 77, "first_name": "x"})})
    assert db.user(ADMIN)["person_file"] == "p1" and not db.shops()


def test_shop_from_a_channel_post_belongs_to_the_number(env):
    bot, bale, ai, db = env
    consent(bot, ADMIN)
    channel = {"id": -100, "type": "channel", "title": "مزون بهار", "username": "Mezon_Bahar"}
    for _ in range(2):  # forwarding twice makes one shop
        press(bot, ADMIN, "adm:newshop")
        bot.handle({"message": msg(ADMIN, "x", forward_from_chat=channel)})
        say(bot, ADMIN, "09120000005")
    assert len(db.shops()) == 1
    shop = db.shop("mezon_bahar")
    assert (shop["name"], shop["owner_id"]) == ("مزون بهار", 0)
    say(bot, 6, "/start mezon_bahar")
    consent(bot, 6)
    assert db.shop("mezon_bahar")["owner_id"] == 0
    consent(bot, 5)
    assert db.shop("mezon_bahar")["owner_id"] == 5 and texts.M_SHOP in str(bot.keyboard(5))
