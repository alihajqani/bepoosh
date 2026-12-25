"""What the AI models are asked. Changing a word here changes the pictures: test with real photos first."""

TRY_ON_PROMPT = """Edit a real photo; do not create a new one.
Image 1 is the customer. Image 2 is the item to try on.
Change only what is needed for the customer to wear the item.

1. BODY IS FIXED. Keep the exact shoulder width, chest, belly, waist, arm and leg thickness, height and \
head-to-body proportion of image 1. Never make the person broader, slimmer, taller or more muscular.
2. FIT THE ITEM TO THE BODY, never the body to the item. Image 2 shows how the item looks, not how large it is \
on this person.
3. SAME CAMERA. Head, shoulders, hands and legs stay at the same place and size in the frame. No zoom, crop or \
new angle.
4. KEEP IDENTICAL: face, expression, hair, skin, hands, held objects, watch, glasses, all other clothes, \
background and light.
5. COPY THE ITEM: exact colours, as muted or as bright as in image 2, pattern and its scale, collar, buttons, pockets, sleeve length, hem and its own \
labels. Closed stays closed, open stays open. Fully replace the old clothes where the item covers them. \
Nothing of the old top may remain or shape the new one: no second collar, lapel, zip, flap, hood, quilting or layer. \
The item has exactly the collar, the front edge and the rows of buttons that image 2 shows, and no more.
6. WEAR IT THE SAME WAY. If the old top was tucked in, tuck the new one in and keep the belt visible; if it hung \
over the trousers, let the new one hang.
7. BE HONEST, NOT FLATTERING. Folds, tightness and shadows follow this body, this pose and the light of image 1.

Return one photorealistic photo with the aspect ratio of image 1. Add no text, logo or watermark that is not on \
the item."""

# The first look: one cheap question per photo. Its answers are listed in replies.PROBLEMS and replies.ADVICE.
PERSON_PROMPT = (
    "You check photos for a clothes try-on service. The image should show the customer, who will be edited to wear "
    "another item. Reply with JSON only, no prose: "
    '{"person": one of "ok","none","multiple","minor","explicit", '
    '"photo": one of "good","cut","turned","covered","unclear", "box": [ymin,xmin,ymax,xmax]}. '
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
    "from the outer edge of one arm to the outer edge of the other; null if there is no person."
)

ITEM_PROMPT = (
    "You check photos for a clothes try-on service. The image should show a garment or fashion accessory to try on. "
    "Reply with JSON only, no prose: "
    '{"garment": one of "ok","none","underwear","explicit", '
    '"photo": one of "good","several","cut","covered","unclear", "box": [ymin,xmin,ymax,xmax]}. '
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
    "there is none."
)

# Its answers are read by quality.FLAWS.
QUALITY_PROMPT = (
    "Image 1 is a customer's real photo. Image 2 is an edited copy in which the customer tries on one new item: "
    "clothing, shoes, a bag, a hat, glasses, a watch or jewellery. Image 3 is the shop photo of that item. "
    "Only the item should have changed. "
    "Compare them strictly. The new item, and what it covers or replaces, is expected and is not a fault. "
    "Reply with JSON only: "
    '{"body":"same"|"changed","pose":"same"|"changed","objects":"same"|"changed","face":"same"|"changed",'
    '"framing":"same"|"changed","skin":"same"|"changed","item":"same"|"changed","why":"max 12 words"}. '
    "body: shoulder and torso width compared with the head, and how far down the hands and hips are. "
    "pose: position of arms, hands and legs. "
    "objects: things held or worn that are not clothes, such as glasses or a watch, are still there. "
    "framing: same crop and same size of the person in the frame. "
    "skin: changed if chest, belly, back or thighs are bare in image 2 but were covered in image 1, unless image 3 "
    "is an item that leaves them bare. "
    "item: changed if the worn item differs from image 3 in a way a buyer would notice: open instead of closed or "
    "closed instead of open, a second collar or layer, an extra row of buttons, another colour or pattern."
)
