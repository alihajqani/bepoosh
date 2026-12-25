"""The first look at each photo, before the expensive picture: free where possible, a word of advice, never a wall."""
import io
import json

import pytest
from PIL import Image, ImageEnhance, ImageFilter

from bepoosh import texts
from bepoosh.ai.first_look import look_at_item, look_at_person, weak_spot
from bepoosh.ai.photos import prepare
from bepoosh.ai.provider import Provider
from bepoosh.ai.replies import Check, Cost, ProviderError, TryOn
from bepoosh.db import DB
from helpers import SCRIPT, SEEN, FakeAI, consent, go_on, later, paying, photo, press, say, send, try_on

BOX = (0.3, 0.1, 0.7, 0.9)


def changed(data, change):
    out = io.BytesIO()
    change(Image.open(io.BytesIO(data))).save(out, "JPEG")
    return out.getvalue()


def blurred(data):
    return changed(data, lambda i: i.filter(ImageFilter.GaussianBlur(12)))


def dark(data):
    return changed(data, lambda i: ImageEnhance.Brightness(i).enhance(0.1))


# ---- the free part

def test_blurred_dark_and_tiny_photos_are_seen_without_ai():
    good = photo()
    assert weak_spot(good) == "" and weak_spot(blurred(good)) == "blurry" and weak_spot(dark(good)) == "dark"
    assert weak_spot(photo((300, 400))) == "small"


def test_a_plain_item_on_a_plain_wall_is_not_blurry():
    out = io.BytesIO()
    wall = Image.new("RGB", (900, 1200), "white")
    wall.paste((200, 180, 150), (200, 200, 700, 1000))
    wall.save(out, "JPEG")
    assert weak_spot(out.getvalue()) == ""


def test_a_ring_in_the_middle_of_a_white_page_is_not_blurry():
    out, page = io.BytesIO(), Image.new("RGB", (1000, 1000), "white")
    page.paste(Image.open(io.BytesIO(photo((130, 130)))), (520, 520))
    page.save(out, "JPEG")
    assert weak_spot(out.getvalue()) == "" and weak_spot(blurred(out.getvalue())) == "blurry"


def test_a_person_far_away_is_seen_from_the_box():
    ai = FakeAI()
    ai.person = Check(box=(0.45, 0.4, 0.55, 0.7))
    assert look_at_person(ai, photo((900, 900))).advice == "far"
    ai.person = Check(box=BOX)
    assert look_at_person(ai, photo((900, 900))).advice == ""


def test_a_weak_item_photo_costs_nothing():
    ai = FakeAI()
    assert look_at_item(ai, blurred(photo())) == Check(advice="blurry") and not ai.checked


def test_a_huge_phone_photo_is_opened_small_and_upright():
    out, turned = io.BytesIO(), Image.Exif()
    turned[0x0112] = 6  # the phone was held upright, the file lies on its side
    Image.open(io.BytesIO(photo((6000, 4500)))).save(out, "JPEG", exif=turned)
    image = Image.open(io.BytesIO(prepare(out.getvalue())))
    assert image.size == (960, 1280) and not image.getexif()


# ---- the photo of the person, when it arrives

def test_a_good_photo_is_looked_at_once_and_praised(env):
    bot, bale, ai, db = env
    consent(bot)
    ai.person, ai.result = Check(box=BOX, cost=Cost(0.0003, 95)), TryOn(photo(), Cost(0.0347, 10_084))
    send(bot, "p1")
    assert bale.texts(1)[-2:] == [texts.LOOKING, texts.PERSON_GOOD]
    send(bot, "g1")
    send(bot, "g2")
    assert ai.checked == ["person", "item", "item"] and len(bale.photos) == 2
    assert ai.asked_width and db.stats()["provider_cost_toman"] >= 95 + 2 * (95 + 10_084)  # nothing goes uncounted


@pytest.mark.parametrize("problem", ["none", "multiple", "minor", "explicit"])
def test_a_refused_person_hears_it_at_once_and_the_next_photo_is_again_the_person(env, problem):
    bot, bale, ai, db = env
    consent(bot)
    ai.person = Check(problem, advice="cut")
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.OWN_PROBLEMS[problem] and not bale.sent[-1][2]
    ai.person = Check()
    send(bot, "g1")
    assert db.user(1)["person_file"] == "g1" and not bale.photos


def test_advice_comes_with_a_way_to_go_on(env):
    bot, bale, ai, db = env
    consent(bot)
    ai.person, ai.result = Check(advice="turned", box=BOX), TryOn(photo())
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.better_person("turned") and db.user(1)["person_file"] is None
    press(bot, 1, go_on(bale))
    assert bale.texts(1)[-1] == texts.GOT_PERSON
    send(bot, "g1")
    assert len(bale.photos) == 1 and ai.checked == ["person", "item"]  # neither asked nor paid for again


def test_a_better_photo_replaces_the_weak_one(env):
    bot, bale, ai, db = env
    consent(bot)
    ai.person = Check(advice="cut")
    send(bot, "p1")
    old, ai.person = go_on(bale), Check()
    send(bot, "g2")
    press(bot, 1, old)  # an old button must not bring the weak photo back
    assert db.user(1)["person_file"] == "g2" and bale.texts(1)[-1] == texts.GOT_PERSON


def test_a_file_that_is_no_photo_is_refused_at_once(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files["p1"] = b"junk"
    send(bot, "p1")
    assert bale.texts(1)[-1] == texts.UNREADABLE and db.user(1)["person_file"] is None and not ai.checked


def test_photos_without_a_try_on_stop_costing_after_ten_a_day(env):
    bot, bale, ai, db = env
    consent(bot)
    for _ in range(12):
        db.set_person(1, None)
        send(bot, "p1")
    assert ai.checked == ["person"] * 10 and bale.texts(1)[-1] == texts.GOT_PERSON


def test_a_garment_sent_right_behind_the_person_gets_one_answer(env):
    """An album: the job starts while the person is still being looked at, and answers for both."""
    bot, bale, ai, db = env
    consent(bot)
    waiting = []
    bot.quick = type("Later", (), {"submit": staticmethod(lambda fn, *a: waiting.append((fn, a)))})()
    ai.person = Check("multiple")
    try_on(bot)
    for fn, args in waiting:
        fn(*args)
    assert bale.texts(1).count(texts.OWN_PROBLEMS["multiple"] + " " + texts.REFUNDED) == 1
    assert texts.OWN_PROBLEMS["multiple"] not in bale.texts(1) and texts.PERSON_GOOD not in bale.texts(1)


def test_a_slow_look_says_nothing_about_a_photo_that_was_replaced(env):
    bot, bale, ai, db = env
    consent(bot)
    waiting = []
    bot.quick = type("Later", (), {"submit": staticmethod(lambda fn, *a: waiting.append((fn, a)))})()
    send(bot, "p1")
    say(bot, 1, "/me")
    before = len(bale.sent)
    ai.person = Check(advice="cut")
    waiting[0][0](*waiting[0][1])
    assert len(bale.sent) == before and db.user(1)["person_file"] is None


# ---- the photo of the item, before the picture is made

@pytest.mark.parametrize("advice", ["several", "cut", "covered", "unclear"])
def test_a_weak_item_stops_before_the_picture_and_gives_the_money_back(env, advice):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice=advice)
    try_on(bot)
    assert not ai.made and db.user(1)["balance"] == 50_000 and not db.unbalanced()
    assert bale.texts(1)[-1] == texts.better_item(advice)
    assert db.user(1)["person_file"] == "p1"  # only the item is asked for again
    press(bot, 1, go_on(bale))
    assert ai.made == 1 and len(bale.photos) == 1 and db.user(1)["balance"] == 25_000


def test_going_on_does_not_open_the_door_to_what_is_never_done(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="covered")
    try_on(bot)
    ai.item = Check("underwear")
    press(bot, 1, go_on(bale))
    assert not ai.made and db.user(1)["balance"] == 50_000
    assert bale.texts(1)[-1] == texts.GARMENT_PROBLEMS["underwear"] + " " + texts.REFUNDED


def test_a_blurred_item_can_be_used_anyway(env):
    bot, bale, ai, db = paying(env)
    bale.files["g1"] = blurred(photo())
    try_on(bot)
    assert ai.checked == ["person"] and bale.texts(1)[-1].startswith(texts.better_item("blurry"))
    press(bot, 1, go_on(bale))
    assert len(bale.photos) == 1


def test_tapping_twice_makes_one_picture(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="cut")
    try_on(bot)
    button = go_on(bale)
    press(bot, 1, button)
    press(bot, 1, button)
    assert len(bale.photos) == 1 and db.user(1)["balance"] == 25_000


def test_going_on_without_money_leads_to_the_wallet_and_still_works_after_it(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="cut")
    try_on(bot)
    db.grant(1, toman=-50_000)
    press(bot, 1, go_on(bale))
    assert "topup:0" in str(bale.sent[-1][2])
    db.grant(1, toman=50_000)
    press(bot, 1, go_on(bale))
    assert len(bale.photos) == 1


def test_advice_about_the_person_found_by_the_job(env):
    bot, bale, ai, db = paying(env)
    db.set_person(1, "p1")  # from before the first look existed, or it failed
    ai.person, ai.result = Check(advice="covered", box=BOX), TryOn(photo())
    send(bot, "g1")
    assert ai.checked == ["person"] and db.user(1)["balance"] == 50_000 and db.user(1)["person_file"] is None
    assert bale.texts(1)[-1] == texts.better_person("covered", again=True)
    press(bot, 1, go_on(bale))
    assert len(bale.photos) == 1 and db.user(1)["person_file"] == "p1" and ai.checked == ["person", "item"]


def test_delete_my_photo_forgets_the_weak_one_too(env):
    bot, bale, ai, db = env
    consent(bot)
    ai.person = Check(advice="cut")
    send(bot, "p1")
    say(bot, 1, "/delete")
    press(bot, 1, go_on(bale))
    assert db.user(1)["person_file"] is None and bale.texts(1)[-1] == texts.ASK_PERSON


def test_held_photos_are_forgotten_after_ten_minutes(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot)
    ai.person = Check(advice="cut")
    send(bot, "p1")
    bot.forget_photos()
    assert bot._held
    later(monkeypatch, 11 * 60)
    press(bot, 1, go_on(bale))  # too late, cleaned up or not
    assert bale.texts(1)[-1] == texts.ASK_PERSON and db.user(1)["person_file"] is None
    bot.forget_photos()
    assert not bot._held


def test_a_photo_after_ten_minutes_is_taken_as_the_person_and_the_customer_hears_it(env, monkeypatch):
    """It may well be the next garment, so there is a button to put that right."""
    bot, bale, ai, db = env
    consent(bot)
    try_on(bot)
    later(monkeypatch, 11 * 60)
    before = len(bale.sent)
    send(bot, "g2")
    new = bale.sent[before:]
    assert [t for _, t, _ in new] == [texts.EXPIRED, texts.LOOKING, texts.PERSON_GOOD]
    assert new[0][2][0][0]["callback_data"] == "newme" and len(bale.photos) == 1
    press(bot, 1, "newme")
    before = len(bale.sent)
    send(bot, "p1")
    assert texts.EXPIRED not in [t for _, t, _ in bale.sent[before:]]  # they know, they have just reset it


def test_a_photo_that_expires_while_its_job_waits_is_not_looked_at_again(env, monkeypatch):
    bot, bale, ai, db = env
    consent(bot)
    send(bot, "p1")
    waiting = []
    bot.pool = type("Later", (), {"submit": staticmethod(lambda fn, *a: waiting.append((fn, a)))})()
    send(bot, "g1")
    later(monkeypatch, 11 * 60)
    waiting[0][0](*waiting[0][1])
    assert ai.checked == ["person", "item"] and len(bale.photos) == 1


def test_customers_read_how_long_their_photo_stays():
    assert all("۱۰ دقیقه" in text for text in (texts.WELCOME, texts.GOT_PERSON, texts.PERSON_GOOD, texts.EXPIRED))


# ---- the customer was warned and went on: the picture is sent and paid, good or not

def warned(env, faults):
    bot, bale, ai, db = paying(env)
    ai.item, ai.flaw_list = Check(advice="covered"), faults
    try_on(bot)
    assert db.user(1)["balance"] == 50_000 and "هزینه‌ی امتحان کم می‌شود" in bale.texts(1)[-1]
    press(bot, 1, go_on(bale))
    return bot, bale, ai, db


def test_a_warned_customer_gets_the_poor_picture_and_pays(env):
    bot, bale, ai, db = warned(env, [["body 29% -> 40%"], ["face"]])
    assert ai.made == 2 and len(bale.photos) == 1 and ai.asked_anyway
    assert db.user(1)["balance"] == 25_000 and not db.unbalanced()
    assert texts.WARNED_RESULT in bale.texts(1)[-1] or texts.WARNED_RESULT in bale.texts(1)[-2]


def test_a_good_picture_of_a_warned_customer_is_not_called_poor(env):
    bot, bale, ai, db = warned(env, [["face"], ["pose"]])
    assert len(bale.photos) == 1 and not [t for t in bale.texts(1) if texts.WARNED_RESULT in t]


@pytest.mark.parametrize("fault", ["skin", "framing 896x1200"])
def test_bare_skin_and_broken_pictures_are_not_sent_even_then(env, fault):
    bot, bale, ai, db = warned(env, [["body", fault], [fault]])
    assert not bale.photos and db.user(1)["balance"] == 50_000
    assert bale.texts(1)[-1] == texts.NOT_REAL_ENOUGH


def test_the_warning_on_arrival_counts_for_every_garment_after_it(env):
    bot, bale, ai, db = paying(env)
    ai.person = Check(advice="turned")
    send(bot, "p1")
    press(bot, 1, go_on(bale))
    ai.flaw_list = [["body"], ["body"], ["body"], ["body"]]
    send(bot, "g1")
    send(bot, "g2")
    assert len(bale.photos) == 2 and db.user(1)["balance"] == 0


def test_the_free_part_warns_too(env):
    bot, bale, ai, db = paying(env)
    bale.files["p1"] = dark(photo())
    send(bot, "p1")
    press(bot, 1, go_on(bale))
    ai.flaw_list = [["body"], ["body"]]
    send(bot, "g1")
    assert len(bale.photos) == 1 and db.user(1)["balance"] == 25_000


def test_a_warned_customer_does_not_pay_for_our_own_failure(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="cut")
    try_on(bot)
    ai.try_on = lambda *a, **k: (_ for _ in ()).throw(ProviderError("busy", "HTTP 503"))
    press(bot, 1, go_on(bale))
    assert not bale.photos and db.user(1)["balance"] == 50_000 and bale.texts(1)[-1] == texts.FAILED


def test_a_photo_deleted_during_the_job_is_not_held(env):
    bot, bale, ai, db = paying(env)
    ai.item = Check(advice="cut")
    look = ai.check_item
    ai.check_item = lambda photo: (say(bot, 1, "/delete"), look(photo))[1]
    try_on(bot)
    assert not bot._held and not bale.sent[-1][2] and db.user(1)["balance"] == 50_000
    assert bale.texts(1)[-1] == texts.WEAK_ITEM["cut"] + " " + texts.REFUNDED  # no word about a button that is not there


def test_a_weak_photo_used_anyway_is_still_checked_for_safety(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files["p1"] = blurred(photo())
    send(bot, "p1")
    assert not ai.checked and bale.texts(1)[-1] == texts.better_person("blurry")
    ai.person = Check("minor")
    press(bot, 1, go_on(bale))
    assert ai.checked == ["person"] and db.user(1)["person_file"] is None
    assert bale.texts(1)[-1] == texts.OWN_PROBLEMS["minor"]


def test_a_weak_photo_used_anyway_is_not_advised_against_twice(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files["p1"], ai.person = dark(photo()), Check(advice="cut")
    send(bot, "p1")
    press(bot, 1, go_on(bale))
    assert bale.texts(1)[-1] == texts.PERSON_GOOD and db.user(1)["person_file"] == "p1"
    send(bot, "g1")
    assert len(bale.photos) == 1 and ai.checked == ["person", "item"]


# ---- the requests and the database

def test_each_check_sends_one_photo(server):
    SCRIPT.extend([(200, {"choices": [{"message": {"content": '{"person":"ok","photo":"cut","box":[100,300,900,700]}'}}]}),
                   (200, {"choices": [{"message": {"content": '{"garment":"ok","photo":"good"}'}}]})])
    ai = Provider("K", server, "m", "v")
    assert ai.check_person(photo()) == Check(advice="cut", box=BOX) and ai.check_item(photo()) == Check()
    kinds = [[p["type"] for p in json.loads(body)["messages"][0]["content"]] for _, _, body in SEEN]
    assert kinds == [["text", "image_url"]] * 2


def test_every_advice_has_a_text():
    from bepoosh.ai.replies import ADVICE
    for key in ADVICE["person"] | {"small", "dark", "blurry", "far"}:
        assert texts.better_person(key)
    for key in ADVICE["garment"] | {"small", "dark", "blurry"}:
        assert texts.better_item(key)


def test_a_database_from_before_the_first_look_opens(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    db = DB(path)
    db.user(1)
    db.set_person(1, "p1")
    db._conn.close()
    old = sqlite3.connect(path)
    old.execute("ALTER TABLE accounts DROP COLUMN person_check")
    old.commit(); old.close()
    for _ in range(2):  # and once more, now with the new column
        db = DB(path)
        assert db.user(1)["person_file"] == "p1" and db.user(1)["person_check"] is None


def test_the_look_goes_with_the_photo(db, monkeypatch):
    db.user(1)
    db.set_person(1, "a")
    db.keep_check(1, "a", json.dumps(BOX))
    assert json.loads(db.user(1)["person_check"]) == list(BOX)
    db.set_person(1, "b")
    db.keep_check(1, "a", json.dumps(BOX))  # too late
    assert db.user(1)["person_check"] is None
    db.keep_check(1, "b", "null")
    later(monkeypatch, 11 * 60)
    db.forget_old_photos()
    assert db.user(1)["person_file"] is None and db.user(1)["person_check"] is None
