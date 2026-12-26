"""A bad try-on must not reach the customer: what counts as bad, one more try, then the money back."""
import io
import json

import pytest
from PIL import Image, ImageDraw

from bepoosh import texts
from bepoosh.ai import quality
from bepoosh.ai.framing import MAX_RESULT, View, fit_item, hide_face, trim
from bepoosh.ai.photos import BadImage, nearest_ratio
from bepoosh.ai.prompts import CORRECTIONS, CUT_BODY, QUALITY_PROMPT, TRY_ON_PROMPT, WORN_ITEM, try_on_prompt
from bepoosh.ai.provider import Provider, data_url
from bepoosh.ai.quality import flaws
from bepoosh.ai.replies import Check, Cost, ProviderError, TryOn, parse_check
from helpers import SCRIPT, SEEN, consent, image_reply, jpeg, top_up, try_on


def scene(body=(0.35, 0.65), colour="navy", size=(600, 800), kind="JPEG") -> bytes:
    """A person as a block on a plain background; `body` is where the block starts and ends across the frame."""
    image = Image.new("RGB", size, "khaki")
    w, h = size
    ImageDraw.Draw(image).rectangle((w * body[0], h * .3, w * body[1], h * .8), fill=colour)
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


BLOCK = (0.35, 0.3, 0.65, 0.8)  # where `scene()` puts the person


def reply(text):
    return {"choices": [{"message": {"content": text}}], "estimated_cost": {"unit": 0.001, "irt": 200}}


SAME = json.dumps(dict.fromkeys(("body", "parts", "pose", "objects", "face", "framing", "skin", "tone", "item"), "same"))


# ---- what counts as bad ------------------------------------------------------------------
def test_same_body_in_new_clothes_is_fine():
    assert flaws(scene(), scene(colour="maroon", kind="PNG"), BLOCK) == []


def test_a_wider_body_is_caught_without_paying_for_a_check(server):
    found, cost = Provider("K", server, "m", "v").flaws(scene(), scene((0.28, 0.72), "maroon"), jpeg(), BLOCK)
    assert "body" in found[0] and cost == Cost() and not SEEN


def test_a_slightly_wider_body_is_caught_too():
    """A real one from 2026-12-24: 38% became 43%, the arms grew longer, and the customer got the picture."""
    assert "body" in flaws(scene((0.31, 0.69)), scene((0.285, 0.715), "maroon"), (0.31, 0.3, 0.69, 0.8))[0]


def test_another_frame_shape_is_caught():
    assert "framing" in flaws(scene(), scene(colour="maroon", size=(800, 800)), BLOCK)[0]


# photos in no shape the model can be asked for, and the same shape at the size a model returns
OWN_SHAPES = [((777, 1280), (800, 1318)), ((460, 1000), (590, 1283)), ((1280, 615), (1500, 721))]


@pytest.mark.parametrize("size, returned", OWN_SHAPES)
def test_a_picture_in_the_shape_of_the_customers_photo_is_fine(size, returned):
    """2026-12-26: asked for 9:16, the model kept the 777x1280 of the photo, and both pictures were refused."""
    assert flaws(scene(size=size), scene(colour="maroon", size=returned), BLOCK) == []


@pytest.mark.parametrize("size, returned", OWN_SHAPES)
def test_the_body_is_still_compared_in_the_shape_of_the_customers_photo(size, returned):
    assert "body" in flaws(scene(size=size), scene((0.25, 0.75), "maroon", size=returned), BLOCK)[0]


def test_a_shape_that_is_neither_asked_for_nor_the_photos_own_is_refused():
    assert "framing" in flaws(scene(size=(777, 1280)), scene(colour="maroon", size=(848, 1264)), BLOCK)[0]


def test_unknown_body_width_or_unreadable_picture_does_not_condemn_it():
    assert flaws(scene(), scene((0.2, 0.8), "maroon"), None) == []
    assert flaws(scene(), b"not a picture", BLOCK) == []


def test_a_photo_in_an_unusual_shape_is_not_always_refused():
    tall = scene(size=(460, 1000))  # a phone screenshot: the model cannot return this shape
    assert nearest_ratio(tall) == "9:16"
    assert flaws(tall, scene((0.2, 0.8), "maroon", size=(576, 1024)), BLOCK) == []


def test_the_vision_model_reports_pose_and_objects(server):
    SCRIPT.append((200, reply('{"body":"same","pose":"changed","objects":"changed","why":"hands moved"}')))
    found, cost = Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), jpeg(), BLOCK)
    assert found == ["pose", "objects"] and cost.toman == 200


def test_new_bare_skin_and_a_changed_item_are_faults_and_the_item_is_shown(server):
    """2026-12-24: a buttoned shirt came out open over a bare chest that nobody had photographed."""
    SCRIPT.append((200, reply('{"body":"same","skin":"changed","item":"changed"}')))
    item = jpeg(color="green")
    assert Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), item, BLOCK)[0] == ["skin", "item"]
    parts = json.loads(SEEN[0][2])["messages"][0]["content"]
    assert len(parts) == 4 and parts[3]["image_url"]["url"] == data_url(item)


@pytest.mark.parametrize("answer", [(200, reply("no idea")), (200, {}), (400, {}), (402, {})])
def test_a_broken_quality_check_does_not_lose_a_finished_picture(server, answer):
    SCRIPT.append(answer)
    assert Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), jpeg(), BLOCK)[0] == []


# ---- body width from the safety check ----------------------------------------------------
@pytest.mark.parametrize("box, body", [
    ("[200,350,900,640]", (0.35, 0.2, 0.64, 0.9)), ("[200,640,900,350]", None), ("[900,350,200,640]", None),
    ("[0,0]", None), ("null", None), ('["a",1,2,3]', None), ("[0,500,900,510]", None), ("[0,-5,900,4000]", None)])
def test_the_body_box_is_read_or_left_unknown(box, body):
    check = parse_check('{"person":"ok","box":%s}' % box, "person")
    assert check.problem == "ok" and check.box == (pytest.approx(body) if body else None)


# ---- the model works on the part of the photo around the person ---------------------------
BODY = (0.35, 0.24, 0.64, 1.0)  # the customer of 2026-12-24, in a square photo


def test_the_view_holds_the_whole_body_and_makes_it_large():
    photo = scene((0.35, 0.64), size=(640, 640))
    view = View(photo, BODY)
    left, top, right, bottom = view.box
    assert left < 0.35 * 640 and right > 0.64 * 640 and top < 0.24 * 640 and bottom == 640
    assert nearest_ratio(view.photo) == "9:16" and Image.open(io.BytesIO(view.photo)).height == 1280
    assert view.body[2] - view.body[0] == pytest.approx(0.29 * 640 / (right - left)) and view.body[2] - view.body[0] > 0.55


@pytest.mark.parametrize("size, body", [
    ((640, 640), None), ((600, 800), (0.05, 0.05, 0.95, 1.0)), ((460, 1000), (0.02, 0.0, 0.98, 1.0)),
    ((600, 800), (0.2, 0.04, 0.8, 0.97))])  # a view would cut away almost nothing
def test_the_whole_photo_is_used_when_there_is_nothing_to_cut_away(size, body):
    photo = scene(size=size)
    view = View(photo, body)
    assert view.box is None and view.photo == photo and view.put_back(b"PICTURE") == b"PICTURE"
    assert view.body == body


@pytest.mark.parametrize("body", [(0.0, 0.3, 0.3, 1.0), (0.7, 0.0, 1.0, 0.8), (0.4, 0.4, 0.5, 0.6)])
def test_the_view_never_leaves_the_photo(body):
    view = View(scene(size=(1280, 960)), body)
    left, top, right, bottom = view.box
    assert 0 <= left < right <= 1280 and 0 <= top < bottom <= 960


def test_the_new_picture_goes_back_in_its_place_and_the_rest_stays():
    photo = scene((0.35, 0.64), size=(640, 640))
    view = View(photo, BODY)
    done = Image.open(io.BytesIO(view.put_back(jpeg((720, 1280), "red")))).convert("RGB")
    before = Image.open(io.BytesIO(photo)).convert("RGB").resize(done.size)
    zoom = done.width / 640
    near = lambda a, b: all(abs(x - y) < 12 for x, y in zip(a, b))  # noqa: E731
    assert done.width == done.height and zoom * (view.box[2] - view.box[0]) == pytest.approx(720, abs=2)
    for x, y in ((10 * zoom, 300 * zoom), (500 * zoom, 600 * zoom), (600 * zoom, 50 * zoom), (300 * zoom, 50 * zoom)):
        x, y = round(x), round(y)
        assert not view.box[0] * zoom <= x <= view.box[2] * zoom or y < view.box[1] * zoom  # outside the view
        assert near(done.getpixel((x, y)), before.getpixel((x, y)))
    middle = round((view.box[0] + view.box[2]) / 2 * zoom)
    assert near(done.getpixel((middle, round(450 * zoom))), (254, 0, 0))
    assert near(done.getpixel((middle, done.height - 3)), (254, 0, 0))  # no old strip along the photo's own edge


def test_a_tall_phone_photo_keeps_the_detail_the_model_made():
    """2026-12-24: a 768 wide picture was shrunk to 492 to fit a 576x1280 photo, and the fabric blurred."""
    view = View(scene(size=(576, 1280)), (0.25, 0.37, 0.86, 1.0))
    done = Image.open(io.BytesIO(view.put_back(jpeg((768, 1365), "red"))))
    assert (view.box[2] - view.box[0]) * done.width / 576 == pytest.approx(768, abs=3)
    assert done.width / done.height == pytest.approx(576 / 1280, abs=0.01)


def test_the_finished_photo_has_a_size_limit():
    view = View(scene(size=(1280, 1280)), (0.45, 0.4, 0.55, 0.7))  # someone far away
    assert max(Image.open(io.BytesIO(view.put_back(jpeg((768, 1365), "red")))).size) == MAX_RESULT


def test_a_picture_that_cannot_be_put_back_is_an_error_not_a_crash():
    with pytest.raises(BadImage):
        View(scene(size=(640, 640)), BODY).put_back(b"not a picture")


# ---- the item is shown at the body's size: a big item made the model enlarge the body ------
def painted(photo: bytes) -> tuple:
    """Frame size, and the box of everything that is not white, as parts of the frame."""
    image = Image.open(io.BytesIO(photo)).convert("L")
    left, top, right, bottom = image.point(lambda v: 255 if v < 200 else 0).getbbox()
    return image.size, (right - left) / image.width, (bottom - top) / image.height


@pytest.mark.parametrize("size", [(600, 800), (720, 1280), (800, 800), (1280, 720)])
def test_the_item_never_gets_the_frame_of_the_person(size):
    """2026-12-25: with the same frame, the model laid the item's photo over the customer, face and hands included."""
    (width, height), wide, high = painted(fit_item(jpeg((500, 700), "navy"), scene(size=size), 0.45))
    assert abs(width / height - size[0] / size[1]) > 0.2
    assert wide == pytest.approx(0.45, abs=0.01)  # still as wide as the body
    assert high * height / (wide * width) == pytest.approx(700 / 500, abs=0.02)  # not stretched


def on_paper(item=(150, 250, 350, 550), size=(500, 700), paper="white", noise=0) -> bytes:
    """A shop photo: the item with an empty border around it."""
    image = Image.new("RGB", size, paper)
    ImageDraw.Draw(image).rectangle(item, fill="navy")
    if noise:
        image = Image.blend(image, Image.effect_noise(size, 60).convert("RGB"), noise)
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


@pytest.mark.parametrize("paper", ["white", "#e8e8e8"])
def test_an_empty_border_around_the_item_does_not_count(paper):
    _, width, height = painted(fit_item(on_paper(paper=paper), scene(), 0.60))
    assert width == pytest.approx(0.60, abs=0.04)  # the item itself, not its photo
    assert height / width == pytest.approx(300 / 200, abs=0.05)


def test_a_photo_without_an_empty_border_is_kept_whole():
    street = on_paper(noise=0.5)
    assert trim(Image.open(io.BytesIO(street))).size == (500, 700)
    blank = Image.new("RGB", (500, 700), "white")
    assert trim(blank).size == (500, 700)


def test_a_long_item_still_fits_in_the_frame():
    _, width, height = painted(fit_item(jpeg((300, 1200), "navy"), scene(size=(800, 600)), 0.60))
    assert height <= 1 and width / height == pytest.approx(300 / 1200 * 4 / 3, abs=0.01)


def test_a_far_away_person_does_not_shrink_the_item_to_nothing():
    assert painted(fit_item(jpeg(color="navy"), scene(), 0.08))[1] == pytest.approx(0.25, abs=0.01)


def test_the_item_is_cut_out_of_a_wall_when_its_place_is_known():
    wall = on_paper(noise=0.5)  # nothing to trim: the wall is not plain
    box = (150 / 500, 250 / 700, 350 / 500, 550 / 700)
    size, width, _ = painted(fit_item(wall, scene(), 0.60, box))
    assert width == pytest.approx(0.60, abs=0.02)
    cut = Image.open(io.BytesIO(fit_item(wall, scene(), 0.60, box))).convert("L")
    assert cut.getpixel((round(size[0] * .25), size[1] // 2)) < 200  # the item, not the wall, is 60% wide


def test_the_item_keeps_its_details_at_the_size_of_the_body():
    size, width, _ = painted(fit_item(jpeg((960, 1280), "navy"), scene(size=(720, 1280)), 0.70))
    assert width * size[0] >= 960  # as many pixels as in its own photo


def test_the_item_box_is_read_or_left_unknown():
    text = '{"garment":"ok","box":[168,82,917,908]}'
    assert parse_check(text, "garment").box == pytest.approx((0.082, 0.168, 0.908, 0.917))
    assert parse_check('{"garment":"ok"}', "garment").box is None


def test_the_model_gets_the_resized_item_or_the_original_when_the_body_is_unknown(server):
    item = jpeg((500, 700), "navy")
    for body in (BLOCK, None):
        SCRIPT.append((200, image_reply()))
        Provider("K", server, "m", "v").try_on(scene(), item, body)
    sent = [json.loads(body)["messages"][0]["content"][2]["image_url"]["url"] for _, _, body in SEEN]
    assert sent == [data_url(fit_item(item, scene(), 0.30)), data_url(item)]


def test_the_job_works_on_the_view_and_sends_the_whole_photo(env):
    bot, bale, ai, db = env
    consent(bot)
    bale.files["p1"] = scene((0.35, 0.64), size=(640, 640))
    box = (0.1, 0.1, 0.9, 0.9)
    ai.person, ai.item, ai.result = Check(box=BODY), Check(box=box), TryOn(jpeg((720, 1280), "red"), Cost(0.0347, 10_084))
    try_on(bot)
    assert ai.asked_body[2] - ai.asked_body[0] > 0.55  # of the view, not 0.29 of the photo
    assert ai.asked_item == box and ai.compared_with  # the quality check sees the item too
    width, height = Image.open(io.BytesIO(bale.photos[0][1])).size
    assert width == height > 1280


def test_a_picture_that_cannot_be_put_back_gives_the_money_back(env):
    bot, bale, ai, db, before = paying(env)
    bale.files["p1"] = scene((0.35, 0.64), size=(640, 640))
    ai.person = Check(box=BODY)  # and the picture is b"RESULT"
    try_on(bot)
    assert not bale.photos and db.user(1)["balance"] == before and bale.texts(1)[-1] == texts.FAILED


# ---- the request -------------------------------------------------------------------------
def test_the_frame_shape_is_asked_for(server):
    SCRIPT.append((200, image_reply()))
    Provider("K", server, "m", "v").try_on(jpeg((600, 800)), jpeg())
    assert json.loads(SEEN[0][2])["generationConfig"] == {"imageConfig": {"aspectRatio": "3:4"}}


def test_try_on_still_works_if_the_frame_shape_is_refused(server):
    SCRIPT.extend([(400, {"error": "unknown field"}), (200, image_reply(b"OUT"))])
    assert Provider("K", server, "m", "v").try_on(jpeg(), jpeg()).image == b"OUT"
    assert "generationConfig" not in json.loads(SEEN[1][2])


def test_only_pictures_wait_for_the_picture_limit(server, monkeypatch):
    provider = Provider("K", server, "m", "v", rpm=5)
    SCRIPT.extend([(200, reply('{"person":"ok"}')), (200, image_reply()), (200, reply(SAME))])
    provider.check_person(jpeg())
    provider.try_on(jpeg(), jpeg())
    provider.flaws(scene(), scene(colour="maroon"), jpeg())
    assert len(provider.keys.all[0].limit.times) == 1


def test_a_faulty_picture_that_may_be_sent_is_still_checked_for_bare_skin(server):
    provider, wrong = Provider("K", server, "m", "v"), jpeg((400, 800))
    assert provider.flaws(scene(), wrong, jpeg())[0][0].startswith("framing") and not SEEN
    SCRIPT.append((200, reply('{"skin":"changed"}')))
    assert provider.flaws(scene(), wrong, jpeg(), ask_anyway=True)[0][-1] == "skin"


def standing(legs=True, trousers="navy", top="firebrick", feet=800) -> bytes:
    """A person on grass, down to `feet` of 800, or one whose legs were lost."""
    image = Image.new("RGB", (600, 800), "limegreen")
    image.paste(top, (180, 100, 420, 500))
    if legs:
        image.paste(trousers, (200, 500, 400, feet))
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


STANDING = (0.3, 0.12, 0.7, 1.0)
WHOLE = (0.3, 0.12, 0.7, 0.9)  # the feet are in the photo


def test_lost_legs_are_found_without_ai():
    """2026-12-25: a customer got, and paid for, a shirt floating above the grass."""
    assert flaws(standing(), standing(legs=False), STANDING) == ["parts 100% lost"]
    assert flaws(standing(feet=720), standing(legs=False), WHOLE) == ["parts 100% lost"]
    assert quality.serious(["parts 100% lost"], quality.NEVER)


def test_legs_that_are_still_there_are_fine():
    assert flaws(standing(), standing(trousers="beige"), STANDING) == []
    assert flaws(standing(feet=720), standing(trousers="beige", feet=720), WHOLE) == []
    assert flaws(standing(), standing(legs=False), (0.0, 0.1, 1.0, 1.0)) == []  # no scenery to compare with


def test_an_item_in_the_colour_of_the_scenery_is_not_a_lost_body():
    """A green dress on grass: only the vision model can tell."""
    green = standing(trousers="limegreen")
    assert flaws(standing(), green, STANDING) == ["parts 100% lost"]
    assert flaws(standing(), green, STANDING, jpeg(color="limegreen")) == []


def test_the_vision_model_reports_a_lost_part(server):
    SCRIPT.append((200, reply('{"low1":"thighs","low2":"hem of the shirt","parts":"changed","pose":"same"}')))
    assert Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), jpeg(), BLOCK)[0] == ["parts"]


@pytest.mark.parametrize("worn, shop, found", [
    ("open", "closed", ["item"]), ("The shirt is closed with buttons.", "open", ["item"]), ("open", "open", []),
    ("without an opening", "closed", []), ("open", None, []), (None, 3, [])])
def test_an_item_worn_open_that_the_shop_shows_closed_is_a_fault(server, worn, shop, found):
    """2026-12-25: the model wrote "open" and "closed", and still judged "same"."""
    SCRIPT.append((200, reply(json.dumps({**json.loads(SAME), "front2": worn, "front3": shop}))))
    assert Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), jpeg(), BLOCK)[0] == found


def test_the_vision_model_is_asked_about_every_fault_we_read():
    assert all(f'"{name}":"same"|"changed"' in QUALITY_PROMPT for name in quality.FLAWS)


@pytest.mark.parametrize("bare, found", [
    ("arms", []), ("Forearms and hands.", []), ("arms, chest", ["skin"]), ("belly", ["skin"]), ("none", ["skin"]),
    (None, ["skin"]), ("something odd", ["skin"])])
def test_bare_arms_alone_are_not_bare_skin(server, bare, found):
    """2026-12-25: a good T-shirt was refused for its bare arms. Anything unclear still counts."""
    SCRIPT.append((200, reply(json.dumps({**json.loads(SAME), "skin": "changed", "bare2": bare}))))
    assert Provider("K", server, "m", "v").flaws(scene(), scene(colour="maroon"), jpeg(), BLOCK)[0] == found


def test_another_skin_colour_is_worth_one_more_try_not_a_refund():
    assert "tone" in quality.FLAWS and not quality.serious(["tone"])


# ---- the item is worn by someone else ------------------------------------------------------
def test_the_first_look_says_that_someone_wears_the_item_and_where_their_face_is():
    check = parse_check('{"garment":"ok","worn":"yes","face":[100,450,160,500]}', "garment")
    assert check.worn and check.face == pytest.approx((0.45, 0.1, 0.5, 0.16))
    for text in ('{"garment":"ok"}', '{"garment":"ok","worn":"no","face":null}', '{"garment":"ok","face":[1,2]}'):
        assert not parse_check(text, "garment").worn and parse_check(text, "garment").face is None


def test_the_face_is_covered_and_the_rest_is_kept():
    done = Image.open(io.BytesIO(hide_face(jpeg((500, 700), "navy"), (0.4, 0.1, 0.6, 0.3))))
    assert done.size == (500, 700) and min(done.getpixel((250, 140))) > 240
    assert done.getpixel((250, 400))[0] < 20 and done.getpixel((20, 140))[0] < 20
    whole = jpeg()
    assert hide_face(whole, None) == whole


def test_no_model_that_draws_or_judges_sees_the_face(env):
    bot, bale, ai, *_ = env
    consent(bot)
    ai.item = Check(worn=True, face=(0.4, 0.1, 0.6, 0.3))
    try_on(bot)
    for shown in (ai.given, ai.compared_with):
        image = Image.open(io.BytesIO(shown))
        assert min(image.getpixel((image.width // 2, image.height // 5))) > 240


def test_the_image_model_hears_that_someone_else_wears_the_item(server):
    SCRIPT.extend([(200, image_reply()), (200, image_reply())])
    for item in (Check(worn=True), Check()):
        Provider("K", server, "m", "v").try_on(scene(), jpeg(), BLOCK, item)
    texts_sent = [json.loads(body)["messages"][0]["content"][0]["text"] for _, _, body in SEEN]
    assert WORN_ITEM in texts_sent[0] and WORN_ITEM not in texts_sent[1]


# ---- what the image model is told ----------------------------------------------------------
def test_the_model_hears_that_the_photo_cuts_the_body():
    assert CUT_BODY in try_on_prompt(STANDING) and CUT_BODY not in try_on_prompt(WHOLE)
    assert try_on_prompt(None) == TRY_ON_PROMPT


def test_every_fault_has_a_correction():
    assert set(CORRECTIONS) == set(quality.FLAWS)
    told = try_on_prompt(WHOLE, ["parts 84% lost", "pose"])
    assert CORRECTIONS["parts"] in told and CORRECTIONS["pose"] in told and CORRECTIONS["face"] not in told


def test_the_second_try_is_told_what_was_wrong_with_the_first(env):
    """The same request again would only be another throw of the dice."""
    bot, bale, ai, *_ = env
    consent(bot)
    ai.flaw_list = [["parts 84% lost", "pose"], []]
    try_on(bot)
    assert ai.told == [[], ["parts 84% lost", "pose"]]


def test_the_corrections_reach_the_model(server):
    SCRIPT.append((200, image_reply()))
    Provider("K", server, "m", "v").try_on(scene(), jpeg(), BLOCK, None, ["parts"])
    assert CORRECTIONS["parts"] in json.loads(SEEN[0][2])["messages"][0]["content"][0]["text"]


def test_the_view_says_where_the_body_is_inside_it():
    view = View(jpeg((640, 640)), (0.39, 0.28, 0.85, 1.0))
    left, top, right, bottom = view.body
    assert view.box and right - left == pytest.approx(0.46 * 640 / (view.box[2] - view.box[0])) and bottom == pytest.approx(1)
    assert left == pytest.approx((0.39 * 640 - view.box[0]) / (view.box[2] - view.box[0]))


# ---- the job -----------------------------------------------------------------------------
def paying(env):
    bot, bale, ai, db = env
    consent(bot)
    db._conn.execute("UPDATE users SET free=0")
    top_up(bot, db)
    return bot, bale, ai, db, db.user(1)["balance"]


def test_a_bad_picture_is_made_again_and_only_the_good_one_is_sent(env):
    bot, bale, ai, db, before = paying(env)
    ai.flaw_list, ai.flaw_cost = [["body"], []], Cost(0.0007, 200)
    try_on(bot)
    assert ai.made == 2 and len(bale.photos) == 1
    assert db.user(1)["balance"] == before - bot.cfg.price_toman  # charged once
    job = db._one("SELECT * FROM jobs")
    assert job["status"] == "done" and job["cost_toman"] == 95 + 2 * (10_084 + 200)  # the photo of the person was checked before
    assert not [t for t in bale.texts(bot.cfg.admin_id) if "try-on cost" in t]  # the price is not the problem


def test_two_bad_pictures_give_the_money_back_and_say_why(env):
    bot, bale, ai, db, before = paying(env)
    ai.flaw_list = [["body 29% -> 40%"], ["pose", "skin"], ["never asked"]]
    try_on(bot)
    assert ai.made == 2 and not bale.photos
    assert db.user(1)["balance"] == before and not db.unbalanced()
    job = db._one("SELECT * FROM jobs")
    assert job["status"] == "failed" and "skin" in job["reason"] and job["cost_toman"] > 20_000
    assert bale.texts(1)[-1] == texts.NOT_REAL_ENOUGH and texts.REFUNDED in texts.NOT_REAL_ENOUGH


def test_a_failure_during_the_second_try_still_gives_the_money_back(env):
    bot, bale, ai, db, before = paying(env)
    ai.flaw_list = [["body"]]
    first = ai.try_on

    def once(person, garment, body=None, item=None, faults=()):
        if ai.made:
            raise ProviderError("busy", "ReadTimeout")
        return first(person, garment, body, item, faults)
    ai.try_on = once
    try_on(bot)
    assert not bale.photos and db.user(1)["balance"] == before
    assert db._one("SELECT cost_toman FROM jobs")[0] > 10_000  # the first picture was billed


def numbered(ai):
    """Every picture gets its own bytes, so a test can tell which one was sent."""
    def try_on(person, garment, body=None, item=None, faults=()):
        ai.made += 1
        return TryOn(b"PICTURE %d" % ai.made, Cost(0.0347, 10_084))
    ai.try_on = try_on


@pytest.mark.parametrize("faults, sent, made", [
    ([["pose"], []], 2, 2),  # a small fault is worth one more try
    ([["pose"], ["item"]], 2, 2),  # still small: the customer gets it and pays
    ([["pose"], ["item", "objects"]], 1, 2),  # the one with fewer faults
    ([["framing 896x1200"], ["pose"]], 2, 2),
    ([["pose"], ["skin"]], 1, 2),  # the second came out worse: the first is the better one
])
def test_small_faults_do_not_cost_the_customer_the_picture(env, faults, sent, made):
    bot, bale, ai, db, before = paying(env)
    numbered(ai)
    ai.flaw_list = faults
    try_on(bot)
    assert [p for _, p in bale.photos] == [b"PICTURE %d" % sent] and ai.made == made
    assert db.user(1)["balance"] == before - bot.cfg.price_toman and not db.unbalanced()


@pytest.mark.parametrize("fault", ["body 29% -> 40%", "body", "face", "framing", "skin", "parts", "parts 84% lost"])
def test_a_serious_fault_is_never_sent(env, fault):
    bot, bale, ai, db, before = paying(env)
    ai.flaw_list = [[fault], ["pose", fault]]
    try_on(bot)
    assert not bale.photos and db.user(1)["balance"] == before


def test_a_usable_first_picture_is_not_lost_when_the_second_try_fails(env):
    bot, bale, ai, db, before = paying(env)
    numbered(ai)
    ai.flaw_list = [["pose"]]
    first = ai.try_on

    def once(*args):
        if ai.made:
            raise ProviderError("busy", "ReadTimeout")
        return first(*args)
    ai.try_on = once
    try_on(bot)
    assert bale.photos == [(1, b"PICTURE 1")] and db.user(1)["balance"] == before - bot.cfg.price_toman


def test_dear_picture_is_reported_when_the_second_try_brings_none(env):
    """Only one picture was made, so its whole cost counts, not half of it."""
    bot, bale, ai, *_ = paying(env)
    ai.result = TryOn(b"RESULT", Cost(0.06, 18_000))  # more than 60% of the price
    first = ai.try_on

    def once(*args, **kw):
        if ai.made:
            raise ProviderError("busy", "HTTP 503")
        return first(*args, **kw)

    ai.try_on, ai.flaw_list = once, [["pose"]]
    try_on(bot)
    assert [p for _, p in bale.photos] == [b"RESULT"]
    assert any("one try-on cost 18095 toman" in t for t in bale.texts(999))
