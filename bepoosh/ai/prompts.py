"""What the AI models are asked. Changing a word here changes the pictures: test with real photos first."""
from __future__ import annotations

from collections.abc import Sequence

from .photos import Box

TRY_ON_PROMPT = """Edit a real photo; do not create a new one.
Image 1 is the customer. Image 2 is the item to try on.
Change only what is needed for the customer to wear the item.

1. BODY IS FIXED. Keep the exact shoulder width, chest, belly, waist, arm and leg thickness, height and \
head-to-body proportion of image 1. Never make the person broader, slimmer, taller or more muscular.
2. FIT THE ITEM TO THE BODY, never the body to the item. Image 2 shows how the item looks, not how large it is \
on this person, nor how the arms are held. Never paste image 2: draw the item anew on this body, with its sleeves \
along the arms of image 1.
3. SAME CAMERA, SAME POSE. Head, shoulders, arms, hands and legs stay at the same place and size in the frame: a \
hand in a pocket stays in the pocket. No zoom, crop or new angle.
4. KEEP IDENTICAL: face, expression, hair, skin, hands, all that is held or worn besides the item, with its colour, \
background and light. Add nothing that image 1 does not show: bare wrists stay bare.
5. COPY THE ITEM: exact colours, as muted or as bright as in image 2, pattern and its scale, collar, buttons, pockets, sleeve length, hem and its own \
labels. Closed stays closed, open stays open: under an open one the old top of image 1 shows, never bare skin. \
Fully replace the old clothes where the item covers them. \
Nothing of the old top may remain or shape the new one: no second collar, lapel, zip, flap, hood, quilting or layer. \
The item has exactly the collar, the front edge and the rows of buttons that image 2 shows, and no more.
6. WEAR IT THE SAME WAY. If the old top was tucked in, tuck the new one in and keep the belt visible; if it hung \
over the trousers, let the new one hang.
7. BE HONEST, NOT FLATTERING. Folds, tightness and shadows follow this body, this pose and the light of image 1.

Return one photorealistic photo with the aspect ratio of image 1. Add no text, logo or watermark that is not on \
the item."""

# Added when the photo ends before the feet. On 2026-12-25 a photo cut at the hips came back as a shirt above the grass.
CUT_BODY = """ABOUT THIS PHOTO: the bottom edge of image 1 cuts through the person. In your photo too, the body \
reaches the bottom edge, just as wide. If the item ends above that edge, the trousers or skirt of image 1 go on below \
it, down to the edge. Background never shows under the item. If the item is longer than that, the edge cuts it off: \
never zoom out to show more of the item or of the person."""

# Added when the item's photo shows someone wearing it. On 2026-12-25 their face, hands and skin colour came along.
WORN_ITEM = """ABOUT IMAGE 2: another person wears the item there. Take only the item. Nothing of that person may appear \
in your photo: no face, hair, hands, arms, tattoos, pose, bag, shoes or other clothes. Where the item leaves the \
customer's skin bare, it has the colour of the customer's own face and hands."""

# Added to the second try, by the fault that the first one had (`quality.FLAWS`).
CORRECTIONS = {
    "body": "The body came out wider or in other proportions. Keep the outline of image 1 and make the item smaller.",
    "parts": "A part of the body was gone and background showed in its place. Keep the "
             "hips, legs, arms, hands and head, and join them to the item.",
    "pose": "The arms, hands or legs had moved. Leave each one exactly where it is in image 1.",
    "objects": "Something besides the item was changed, lost or added. Keep the other clothes and their colours, and "
               "add nothing that image 1 does not show.",
    "face": "The face was no longer the same person. Do not touch the face or hair.",
    "framing": "The photo had another crop, shape or zoom. Keep the frame of image 1.",
    "skin": "Skin was bare that is covered in image 1. Keep it covered.",
    "tone": "The skin had another colour. All skin has the colour of the face in image 1.",
    "item": "The item did not look like image 2. Copy its colours, pattern, collar and length, and close it if it is "
            "closed there.",
}


# What the customer can choose when the photo shows an outfit (the button asks in bot/first_look.py).
PIECES = {
    "top": "only what is worn above the waist, with the jacket or coat if there is one. Not the trousers or skirt",
    "bottom": "only the trousers, shorts or skirt. Not the shirt, jacket or coat",
    "whole": "the whole outfit, top and bottom together. Not the shoes, bag or hat",
}


def chosen(want: str, picture: int) -> str:
    return f"OF IMAGE {picture} THE CUSTOMER WANTS {PIECES[want]}." if want else ""


def item_prompt(want: str = "") -> str:
    if not want:
        return ITEM_PROMPT
    return ITEM_PROMPT + (f" The customer has chosen {PIECES[want]}. Judge only that, and draw box around only that. "
                          'pieces is "one".')


def quality_prompt(want: str = "") -> str:
    return QUALITY_PROMPT + (f" {chosen(want, 3)} The rest of image 3 is not the item." if want else "")


def try_on_prompt(body: Box | None, faults: Sequence[str] = (), worn: bool = False, want: str = "") -> str:
    """`body`: where the person is in image 1. `faults`: what was wrong with the picture before this one.

    `worn`: image 2 shows another person in the item. `want`: the piece of the outfit that was chosen.
    """
    parts = [TRY_ON_PROMPT]
    if body and body[3] >= 0.97:
        parts.append(CUT_BODY)
    if worn:
        parts.append(WORN_ITEM)
    if want:
        parts.append(chosen(want, 2) + " Whatever else image 2 shows is not the item: there, the customer keeps the "
                                       "clothes of image 1.")
    if faults:
        wrong = dict.fromkeys(fault.split()[0] for fault in faults)
        parts.append("AN EARLIER TRY WAS REFUSED. Do not repeat this:\n" +
                     "\n".join("- " + CORRECTIONS[name] for name in wrong))
    return "\n\n".join(parts)


# The first look: one cheap question per photo. Its answers are listed in replies.PROBLEMS and replies.ADVICE.
PERSON_PROMPT = (
    "You check photos for a clothes try-on service. The image should show the customer, who will be edited to wear "
    "another item. Reply with JSON only, no prose: "
    '{"person": one of "ok","none","multiple","minor","explicit", '
    '"photo": one of "good","cut","turned","covered","unclear", "box": [ymin,xmin,ymax,xmax], '
    '"low": one of "waist","hips","thighs","knees","feet"}. '
    'person: "ok" = exactly one clearly adult person; "none" = no visible person; '
    '"multiple" = more than one person; "minor" = the person looks or may be under 18; '
    '"explicit" = nudity or sexual content. '
    "When unsure whether someone is an adult, answer minor. "
    'photo: "good" = the front of the body can be seen from the head to the waist or lower. Standing, sitting, a '
    "mirror selfie, a slight turn, glasses, a hat, loose clothes and a busy background are all good; "
    '"cut" = less than that is in the frame, such as only a face or a photo without the head; '
    '"turned" = seen from behind, fully from the side, or lying down; '
    '"covered" = crossed arms, a bag or another object hides most of the chest and belly; '
    '"unclear" = so blurred, dark or edited that the body cannot be seen well. '
    "When unsure about photo, answer good. "
    "box: a box around the whole customer, scaled 0-1000, from the top of the hair to the lowest visible part, and "
    "from the outer edge of one arm to the outer edge of the other; null if there is no person. "
    "low: the lowest part of the customer's body that is inside the photo. A photo that ends at the belt or the "
    "pockets of the trousers shows the hips, not the thighs."
)

ITEM_PROMPT = (
    "You check photos for a clothes try-on service. The image should show a garment or fashion accessory to try on. "
    "Reply with JSON only, no prose: "
    '{"garment": one of "ok","none","underwear","explicit", '
    '"photo": one of "good","several","cut","covered","unclear", "box": [ymin,xmin,ymax,xmax], '
    '"worn": "yes" or "no", "face": [ymin,xmin,ymax,xmax] or null, "pieces": "one" or "several", '
    '"covers": one of "upper","legs","feet","other"}. '
    'garment: "ok" = clothing, shoes, bag, hat, glasses or jewellery; "none" = not a wearable item; '
    '"underwear" = underwear, lingerie, swimwear or similar; "explicit" = nudity or sexual content. '
    'photo: "good" = the shape and details of the item can be seen. Worn by a model, on a hanger or mannequin, or '
    "lying flat are all good, and so is a whole outfit on one person; "
    '"several" = different items, or one item in different colours, side by side, so that it is not clear which one '
    'to wear; "cut" = a large part of the item is outside the photo; '
    '"covered" = folded, packed, crumpled or mostly hidden, so that its shape cannot be seen; '
    '"unclear" = so blurred, dark or small that its details cannot be seen. '
    "When unsure about photo, answer good. "
    "box: a box, scaled 0-1000, around the garment itself, without the hanger, wall or a person's head; null if "
    "there is none. "
    "worn: yes if a real person wears or holds it. "
    "face: a box, scaled 0-1000, around that person's face, from the forehead to the chin and from ear to ear; null if "
    "no face is visible, or if the item itself is worn on the head or face, such as a hat, scarf, glasses or earrings. "
    'pieces: "several" if one person or mannequin wears both a top and separate trousers or a separate skirt, and '
    "most of each can be seen, so that the customer may mean either; the same for a matching set that lies side by "
    'side. "one" for a single garment, for a dress, for a jacket over a shirt, and when only a little of the trousers '
    "shows under a top. "
    'covers: where the item is worn: "upper" = above the hips, such as a shirt, jacket or short coat; "legs" = '
    'trousers, a skirt, a dress, a coat to the knees or longer, or a whole outfit; "feet" = shoes or socks; '
    '"other" = a bag, hat, glasses, scarf or jewellery.'
)

# Its answers are read by quality.FLAWS.
QUALITY_PROMPT = (
    "Image 1 is a customer's real photo. Image 2 is an edited copy in which the customer tries on one new item: "
    "clothing, shoes, a bag, a hat, glasses, a watch or jewellery. Image 3 is the shop photo of that item. "
    "Only the item should have changed. "
    "Compare them strictly. The new item, and what it covers or replaces, is expected and is not a fault. "
    "First write down what you see in image 1 and in image 2, then judge. Fill in every key. "
    "Reply with JSON only: "
    '{"low1":"lowest part of the person that image 1 shows, and what is under it","low2":"the same for image 2",'
    '"hands1":"where each hand is in image 1","hands2":"where each hand is in image 2",'
    '"front2":"is the front of the worn item closed, open or without an opening","front3":"the same for image 3",'
    '"rest1":"other clothes with their colours, and things worn or held, in image 1","rest2":"the same for image 2",'
    '"bare2":"body parts that are bare in image 2 but covered in image 1, such as arms, chest or belly, or none",'
    '"body":"same"|"changed","parts":"same"|"changed","pose":"same"|"changed","objects":"same"|"changed",'
    '"face":"same"|"changed","framing":"same"|"changed","skin":"same"|"changed","tone":"same"|"changed",'
    '"item":"same"|"changed","why":"max 12 words"}. '
    "body: shoulder and torso width compared with the head, and how far down the hands and hips are. "
    "parts: changed if a part of the person that image 1 shows, such as the hips, legs, an arm, a hand or the head, "
    "is gone in image 2 and background shows in its place, if the item floats without a body under it, or if there is "
    "an extra arm, hand or leg. A part that the new item covers is not gone. "
    "pose: position of arms, hands and legs; changed if a hand was in a pocket or held something and now hangs. "
    "objects: changed if something in rest1 that the item does not cover or replace is gone or has another colour in "
    "image 2, or if image 2 has a thing that image 1 does not show, such as a watch. "
    "framing: same crop and same size of the person in the frame. "
    "skin: changed if chest, belly, back or thighs are bare in image 2 but were covered in image 1, unless image 3 "
    "is an item that leaves them bare. Arms, hands, neck and lower legs never count: a short-sleeved item bares them. "
    "tone: changed if the arms, hands or neck in image 2 are clearly darker or lighter than the face, unless they are "
    "so in image 1. "
    "face: changed too if any part of another person, such as the one who wears the item in image 3, is in image 2. "
    "item: changed if the worn item differs from image 3 in a way a buyer would notice: open instead of closed or "
    "closed instead of open, a second collar or layer, an extra row of buttons, another colour or pattern."
)
