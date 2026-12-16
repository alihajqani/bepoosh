from bepoosh.ai import Cost, ProviderError, TryOn, Verdict
from bepoosh.bale import BaleError
from bepoosh.bot import iran_mobile
from conftest import msg


def accept(bot, user=1):
    bot.handle({"message": msg(user, "/start")})
    bot.handle({"callback_query": {"id": "q", "from": {"id": user}, "data": "accept"}})


def share_phone(bot, user=1, number="+98 912 345 6789", owner="same"):
    contact = {"phone_number": number, "first_name": "x"}
    if owner is not None:
        contact["user_id"] = user if owner == "same" else owner
    bot.handle({"message": msg(user, contact=contact)})


def consent(bot, user=1):
    """Terms accepted and phone shared: ready to use, with the free tries."""
    accept(bot, user)
    share_phone(bot, user, f"0912000{user:04d}")


def top_up(bot, db, user=1, index=0, charge="ch1"):
    bot.handle({"callback_query": {"id": "q", "from": {"id": user}, "data": f"topup:{index}"}})
    params = bot.bale.calls[-1][1]
    paid = {"successful_payment": {"invoice_payload": params["payload"],
                                   "total_amount": params["prices"][0]["amount"],
                                   "telegram_payment_charge_id": charge, "provider_payment_charge_id": "w"}}
    bot.handle({"message": msg(user, **paid)})


def try_on(bot, user=1, person="p1", garment="g1"):
    bot.handle({"message": msg(user, photo=person)})
    bot.handle({"message": msg(user, photo=garment)})


def test_nothing_works_before_consent(env):
    bot, bale, ai, db = env
    bot.handle({"message": msg(1, photo="p1")})
    assert "قبول" in bale.sent[-1][2][0][0]["text"]
    assert db.user(1)["person_file"] is None


def test_happy_path_sends_photo_and_charges_once(env):
    bot, bale, ai, db = env
    consent(bot)
    try_on(bot)
    assert bale.photos == [(1, b"RESULT")]
    user = db.user(1)
    assert (user["free"], user["person_file"]) == (1, "p1")  # person remembered for the next garment
    bot.handle({"message": msg(1, photo="g2")})
    assert len(bale.photos) == 2 and db.user(1)["free"] == 0
    assert "topup:0" in str(bale.sent[-1][2])  # out of free tries: wallet top-ups offered


def test_picks_largest_photo_size(env):
    bot, bale, ai, db = env
    consent(bot)
    bot.handle({"message": msg(1, photo="p1")})
    assert db.user(1)["person_file"] == "p1"


def test_rejected_garment_refunds_and_keeps_person(env):
    bot, bale, ai, db = env
    ai.verdict = Verdict("ok", "underwear")
    consent(bot)
    try_on(bot)
    assert not bale.photos and db.user(1)["free"] == 2 and db.user(1)["person_file"] == "p1"
    assert "لباس زیر" in bale.texts(1)[-1]


def test_minor_blocks_and_forgets_person_photo(env):
    bot, bale, ai, db = env
    ai.verdict = Verdict("minor", "ok")
    consent(bot)
    try_on(bot)
    assert not bale.photos and db.user(1)["free"] == 2 and db.user(1)["person_file"] is None
    assert "۱۸" in bale.texts(1)[-1]


def test_provider_failure_refunds_and_account_error_alerts_admin_once(env):
    bot, bale, ai, db = env
    ai.error = ProviderError("account", "HTTP 402")
    consent(bot)
    try_on(bot)
    bot.handle({"message": msg(1, photo="g2")})
    assert db.user(1)["free"] == 2 and not bale.photos
    assert len(bale.texts(999)) == 1  # second failure did not alert again within the hour


def test_failed_delivery_is_refunded(env):
    bot, bale, ai, db = env
    bale.photo_error = BaleError("sendPhoto", 500, "boom")
    consent(bot)
    try_on(bot)
    assert db.user(1)["free"] == 2


def test_expired_person_file_is_cleared(env):
    bot, bale, ai, db = env
    consent(bot)
    bot.handle({"message": msg(1, photo="p1")})
    del bale.files["p1"]
    bot.handle({"message": msg(1, photo="g1")})
    assert db.user(1)["person_file"] is None and db.user(1)["free"] == 2
    assert "دوباره عکس خودتان" in bale.texts(1)[-1]


def test_bad_image_bytes(env):
    bot, bale, ai, db = env
    bale.files["g1"] = b"junk"
    consent(bot)
    try_on(bot)
    assert db.user(1)["free"] == 2 and ai.checked == 0  # junk never reached the provider


def test_topup_flow_and_charging(env):
    bot, bale, ai, db = env
    consent(bot)
    bot.handle({"callback_query": {"id": "q", "from": {"id": 1}, "data": "topup:0"}})
    method, params = bale.calls[-1]
    assert method == "sendInvoice" and params["prices"][0]["amount"] == 500_000  # 50,000 toman in rial
    assert len(params["title"]) <= 32 and len(params["description"]) <= 255
    payload = params["payload"]
    pre = {"id": "pc", "from": {"id": 1}, "invoice_payload": payload, "total_amount": 500_000, "currency": "IRR"}
    bot.handle({"pre_checkout_query": pre})
    assert bale.calls[-1][1]["ok"] is True
    bot.handle({"pre_checkout_query": {**pre, "total_amount": 1}})
    assert bale.calls[-1][1]["ok"] is False
    paid = {"successful_payment": {"invoice_payload": payload, "total_amount": 500_000,
                                   "telegram_payment_charge_id": "ch1", "provider_payment_charge_id": "w1"}}
    bot.handle({"message": msg(1, **paid)})
    bot.handle({"message": msg(1, **paid)})  # delivered twice
    assert db.user(1)["balance"] == 50_000
    assert "۵۰٬۰۰۰" in bale.texts(1)[-1]


def test_wallet_pays_after_free_tries_and_shows_what_was_charged(env):
    bot, bale, ai, db = env
    consent(bot)
    top_up(bot, db)  # 50,000 toman = 2 tries at 25,000
    bot.handle({"message": msg(1, photo="p1")})
    for garment in ("g1", "g2", "g1", "g2"):  # 2 free + 2 paid
        bot.handle({"message": msg(1, photo=garment)})
    assert len(bale.photos) == 4
    user = db.user(1)
    assert (user["free"], user["balance"]) == (0, 0)
    assert "۲۵٬۰۰۰ تومان از کیف پول کم شد" in [t for t in bale.texts(1) if "کم شد" in t][-1]
    jobs = db._conn.execute("SELECT kind, charged, cost_toman FROM jobs ORDER BY id").fetchall()
    assert [(j["kind"], j["charged"]) for j in jobs] == [("free", 0)] * 2 + [("paid", 25_000)] * 2
    assert all(j["cost_toman"] == 10_274 for j in jobs)  # check 190 + try-on 10,084 recorded for every job
    assert "topup:0" in str(bale.sent[-1][2])  # wallet empty: top-up offered
    bot.handle({"message": msg(1, photo="g1")})
    assert len(bale.photos) == 4 and "کافی نیست" in bale.texts(1)[-1]


def test_failed_job_refunds_the_wallet_and_still_records_cost(env):
    bot, bale, ai, db = env
    consent(bot)
    top_up(bot, db)
    db.user(1)
    db._conn.execute("UPDATE users SET free=0 WHERE id=1")
    ai.error = ProviderError("bad", "boom")
    try_on(bot)
    assert db.user(1)["balance"] == 50_000 and not bale.photos
    bale.photo_error = BaleError("sendPhoto", 500, "boom")
    ai.error = None
    bot.handle({"message": msg(1, photo="g2")})
    assert db.user(1)["balance"] == 50_000  # delivery failed: refunded
    cost = db._conn.execute("SELECT cost_toman FROM jobs ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert cost == 10_274  # the provider did charge us, and we kept the record


def test_expensive_job_alerts_admin_about_margin(env):
    bot, bale, ai, db = env
    ai.result = TryOn(b"RESULT", Cost(0.06, 20_000))
    consent(bot)
    try_on(bot)
    assert any("20190" in t for t in bale.texts(999))


def test_unmatched_payment_alerts_admin(env):
    bot, bale, ai, db = env
    consent(bot)
    paid = {"successful_payment": {"invoice_payload": "forged", "total_amount": 5,
                                   "telegram_payment_charge_id": "ch9"}}
    bot.handle({"message": msg(1, **paid)})
    assert db.user(1)["balance"] == 0 and bale.texts(999)


def test_topup_off_without_wallet_token(env):
    bot, bale, ai, db = env
    bot.cfg = type(bot.cfg)(**{**bot.cfg.__dict__, "wallet_token": ""})
    consent(bot)
    bot.handle({"message": msg(1, "/wallet")})
    assert "فعال نیست" in bale.texts(1)[-1] and bale.sent[-1][2] is None


def test_wallet_command_aliases_show_balance_and_topups(env):
    bot, bale, ai, db = env
    consent(bot)
    for command in ("/wallet", "/balance", "/buy"):
        bot.handle({"message": msg(1, command)})
        assert "کیف پول شما" in bale.texts(1)[-1] and "topup:1" in str(bale.sent[-1][2])


def test_phone_is_asked_before_anything_else(env):
    bot, bale, ai, db = env
    accept(bot)
    assert bale.markups[-1][1]["keyboard"][0][0]["request_contact"] is True
    bot.handle({"message": msg(1, photo="p1")})  # photo before the phone: asked again, photo not kept
    assert db.user(1)["person_file"] is None and db.user(1)["free"] == 0
    assert bale.markups[-1][1]["keyboard"][0][0]["request_contact"] is True


def test_phone_grants_free_tries_once_per_number_and_hides_the_keyboard(env):
    bot, bale, ai, db = env
    accept(bot, 1)
    share_phone(bot, 1, "09123456789")
    assert (db.user(1)["phone"], db.user(1)["free"]) == ("989123456789", 2)
    assert bale.markups[-1][1] == {"remove_keyboard": True} and "۲ امتحان رایگان" in bale.texts(1)[-1]
    accept(bot, 2)  # a second account with the same number
    share_phone(bot, 2, "+989123456789")
    assert db.user(2)["free"] == 0 and "قبلاً استفاده شده" in bale.texts(2)[-2]
    assert "topup:0" in str(bale.sent[-1][2])  # sent straight to the wallet


def test_foreign_and_someone_elses_numbers_are_refused(env):
    bot, bale, ai, db = env
    accept(bot)
    share_phone(bot, 1, "+44 7911 123456")
    share_phone(bot, 1, "09123456789", owner=777)  # a contact card of another Bale user
    share_phone(bot, 1, "abc")
    assert db.user(1)["phone"] is None and db.user(1)["free"] == 0
    assert bale.texts(1).count(bale.texts(1)[-1]) == 3 and "معتبر نبود" in bale.texts(1)[-1]


def test_iran_mobile_normalisation():
    for raw in ("09123456789", "+989123456789", "989123456789", "9123456789", "0098 912 345 6789", "۰۹۱۲۳۴۵۶۷۸۹"):
        assert iran_mobile(raw) == "989123456789", raw
    for raw in ("", "0912", "+441234567890", "02112345678", "09123456789012"):
        assert iran_mobile(raw) is None, raw


def test_delete_and_stats_permissions(env):
    bot, bale, ai, db = env
    consent(bot)
    bot.handle({"message": msg(1, photo="p1")})
    bot.handle({"message": msg(1, "/delete")})
    assert db.user(1)["person_file"] is None
    bot.handle({"message": msg(1, "/stats")})
    assert "users:" not in bale.texts(1)[-1]  # only the admin sees stats
    bot.handle({"message": msg(999, "/stats")})
    assert "users:" in bale.texts(999)[-1] and "provider_cost_toman" in bale.texts(999)[-1]


def test_group_chats_are_ignored(env):
    bot, bale, ai, db = env
    m = msg(1, "/start")
    m["chat"]["type"] = "group"
    bot.handle({"message": m})
    assert not bale.sent
