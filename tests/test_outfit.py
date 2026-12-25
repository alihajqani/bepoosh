"""Which piece of an outfit, and an item for the legs on a photo that ends at the hips: asked before any money goes."""
import json

import pytest

from bepoosh import texts
from bepoosh.ai.first_look import too_short
from bepoosh.ai.prompts import ITEM_PROMPT, PIECES, QUALITY_PROMPT, item_prompt, quality_prompt, try_on_prompt
from bepoosh.ai.provider import Provider
from bepoosh.ai.replies import Check, parse_check
from helpers import SCRIPT, SEEN, choices, go_on, paying, photo, press, say, send_item, try_on

OUTFIT = Check(worn=True, pieces=True, covers="legs")


@pytest.fixture
def shop(env):
    bot, bale, ai, db = paying(env)
    bale.files.update(p1=photo(), g1=photo(), g2=photo())
    return bot, bale, ai, db, db.user(1)["balance"]


def piece(bale, want):
    return next(c for c in choices(bale) if c.startswith(f"piece:{want}:"))


# ---- which piece
@pytest.mark.parametrize("want", ["top", "bottom", "whole"])
def test_an_outfit_is_asked_about_and_only_the_chosen_piece_is_made(shop, want):
    bot, bale, ai, db, before = shop
    ai.item = OUTFIT
    try_on(bot)
    assert bale.texts(1)[-1] == texts.WHICH_PIECE and not ai.made and db.user(1)["balance"] == before
    press(bot, 1, piece(bale, want))
    assert ai.made == 1 and ai.wanted == ["", want] and len(bale.photos) == 1
    assert db.user(1)["balance"] == before - bot.cfg.price_toman and not db.unbalanced()


def test_a_second_tap_on_a_piece_makes_no_second_picture(shop):
    bot, bale, ai, db, before = shop
    ai.item = OUTFIT
    try_on(bot)
    data = piece(bale, "top")
    press(bot, 1, data)
    press(bot, 1, data)
    press(bot, 1, "piece:evil:" + data.split(":")[2])
    assert ai.made == 1 and db.user(1)["balance"] == before - bot.cfg.price_toman


def test_choosing_a_piece_accepts_nothing_else(shop):
    """A poor picture is still refused and refunded: only "go on with this photo" waives that."""
    bot, bale, ai, db, before = shop
    ai.item, ai.flaw_list = OUTFIT, [["body"], ["body"]]
    try_on(bot)
    press(bot, 1, piece(bale, "top"))
    assert not bale.photos and db.user(1)["balance"] == before


def test_another_garment_or_cancel_is_possible_instead_of_an_answer(shop):
    bot, bale, ai, db, before = shop
    ai.item = OUTFIT
    try_on(bot)
    old = piece(bale, "top")
    ai.item = Check()
    send_item(bot, "g2")
    assert ai.made == 1
    press(bot, 1, old)
    assert ai.made == 1  # the question is over
    ai.item = OUTFIT
    send_item(bot)
    say(bot, 1, texts.M_CANCEL)
    assert ai.made == 1


# ---- the photo ends above the item
@pytest.mark.parametrize("low, covers, short", [
    ("hips", "legs", True), ("waist", "legs", True), ("knees", "legs", False), ("feet", "feet", False),
    ("knees", "feet", True), ("hips", "upper", False), ("hips", "other", False), ("", "legs", False), ("hips", "", False)])
def test_when_a_photo_is_too_short_for_the_item(low, covers, short):
    assert too_short(Check(low=low), Check(covers=covers)) == short


def test_trousers_on_a_half_photo_are_advised_against_and_cost_nothing(shop):
    bot, bale, ai, db, before = shop
    ai.person, ai.item = Check(low="hips"), Check(covers="legs")
    try_on(bot)
    assert texts.WEAK_PERSON["half"] in bale.texts(1)[-1]
    assert not ai.made and db.user(1)["balance"] == before
    press(bot, 1, go_on(bale))  # the customer wants it all the same
    assert ai.made == 1 and db.user(1)["balance"] == before - bot.cfg.price_toman


def test_the_chosen_piece_is_kept_when_the_customer_goes_on(shop):
    bot, bale, ai, db, before = shop
    ai.person, ai.item = Check(low="hips"), OUTFIT
    try_on(bot)
    press(bot, 1, piece(bale, "whole"))
    assert texts.WEAK_PERSON["half"] in bale.texts(1)[-1] and not ai.made
    press(bot, 1, go_on(bale))
    assert ai.made == 1 and ai.wanted[-1] == "whole"


def test_the_top_of_an_outfit_fits_a_half_photo(shop):
    bot, bale, ai, db, before = shop
    ai.person, ai.item = Check(low="hips"), OUTFIT
    try_on(bot)
    press(bot, 1, piece(bale, "top"))
    assert ai.made == 1


# ---- what the models are asked
def test_the_answers_are_read_or_left_unknown():
    item = parse_check('{"garment":"ok","pieces":"several","covers":"legs"}', "garment")
    assert item.pieces and item.covers == "legs"
    odd = parse_check('{"garment":"ok","pieces":["x"],"covers":["legs"]}', "garment")
    assert not odd.pieces and odd.covers == ""
    assert parse_check('{"person":"ok","low":"hips"}', "person").low == "hips"
    assert parse_check('{"person":"ok","low":7}', "person").low == ""


def test_the_choice_reaches_every_model(server):
    assert set(PIECES) == set(texts.PIECES)
    assert item_prompt() == ITEM_PROMPT and quality_prompt() == QUALITY_PROMPT and PIECES["top"] in item_prompt("top")
    SCRIPT.append((200, {"choices": [{"message": {"content": json.dumps({"body": "same"})}}]}))
    Provider("K", server, "m", "v").flaws(photo(), photo(), photo(), None, want="bottom")
    assert PIECES["bottom"] in json.loads(SEEN[0][2])["messages"][0]["content"][0]["text"]
    assert PIECES["top"] in try_on_prompt(None, want="top") and PIECES["top"] not in try_on_prompt(None)
