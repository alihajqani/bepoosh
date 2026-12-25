"""What the tests share: a pretend messenger and AI, the messages a user sends, and shortcuts to a ready user."""
import base64
import io
import json
import time
from http.server import BaseHTTPRequestHandler

from PIL import Image, ImageDraw

from bepoosh.ai.replies import Check, Cost, TryOn
from bepoosh.messenger import MessengerError

ADMIN = 999
SEEN, SCRIPT = [], []  # what the local HTTP server received, and what it will answer
CREDIT = {}  # AvalAI key -> the answer to "how much credit is left"; a missing key gets an error


def jpeg(size=(600, 800), color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def photo(size=(600, 800), color="red") -> bytes:
    """A sharp, bright picture, which passes the free part of the first look."""
    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 40):
        draw.rectangle((x, 0, x + 18, size[1]), fill="white")
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


def inline(bot):
    """Run the bot's background work at once."""
    bot.pool = bot.quick = type("Inline", (), {"submit": staticmethod(lambda fn, *a: fn(*a))})()


class FakeMessenger:
    def __init__(self):
        self.sent, self.photos, self.calls, self.files = [], [], [], {}
        self.markups = []
        self.photo_error = None

    def send(self, chat_id, text, buttons=None, markup=None):
        self.sent.append((chat_id, text, buttons))
        self.markups.append((chat_id, markup))

    def send_photo(self, chat_id, photo, caption, buttons=None, once=False):
        if self.photo_error:
            raise self.photo_error
        self.photos.append((chat_id, photo))
        file_id = f"sent{len(self.photos)}"
        self.files[file_id] = photo
        return {"message_id": len(self.photos), "photo": [{"file_id": file_id, "width": 900, "height": 1200}]}

    def call(self, method, **params):
        self.calls.append((method, params))

    def invoice(self, **params):
        return self.call("sendInvoice", **params)

    def download(self, file_id):
        if file_id not in self.files:
            raise MessengerError("download", 404, "gone")
        return self.files[file_id]

    def deleted(self):
        return [(p["chat_id"], p["message_id"]) for method, p in self.calls if method == "deleteMessage"]

    def texts(self, chat_id=None):
        return [t for c, t, _ in self.sent if chat_id in (None, c)]


class FakeAI:
    def __init__(self):
        self.person, self.item = Check(cost=Cost(0.0003, 95)), Check(cost=Cost(0.0003, 95))  # what it sees
        self.error = None
        self.result = TryOn(b"RESULT", Cost(0.0347, 10_084))
        self.checked = []  # "person" or "item" for each request
        self.made = 0
        self.wanted = []  # the piece of an outfit asked for, in each look at an item
        self.told = []  # the faults each picture was to correct
        self.flaw_list = []  # what the quality check finds in each picture; empty = all good
        self.flaw_cost = Cost()

    def check_person(self, photo):
        return self._check("person", self.person)

    def check_item(self, photo, want=""):
        self.wanted.append(want)
        return self._check("item", self.item)

    def _check(self, name, answer):
        self.checked.append(name)
        if self.error:
            raise self.error
        return answer

    def try_on(self, person, garment, body=None, item=None, faults=()):
        self.asked_body, self.asked_item, self.given = body, item and item.box, garment
        self.told.append(list(faults))
        if self.error:
            raise self.error
        self.made += 1
        return self.result

    def flaws(self, person, picture, garment, body=None, ask_anyway=False, want=""):
        self.compared_with, self.asked_anyway = garment, ask_anyway
        return (self.flaw_list.pop(0) if self.flaw_list else []), self.flaw_cost


class Handler(BaseHTTPRequestHandler):
    """A stand-in for any API: keeps each request in SEEN and answers from SCRIPT."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        SEEN.append((self.path, dict(self.headers), body))
        status, payload = SCRIPT.pop(0) if SCRIPT else (200, {})
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        key = self.headers.get("Authorization", "").removeprefix("Bearer ")
        known = self.path == "/user/v1/credit" and key in CREDIT
        data = json.dumps(CREDIT[key] if known else {}).encode()
        self.send_response(200 if known else 403)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def image_reply(raw=b"IMG"):
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    return {"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]}


def credit(toman, **packages):
    """AvalAI's answer: gifts are only in `total_unit`, and a package works only for its own models."""
    return {"remaining_irt": 0.0, "total_unit": toman / 291_000, "exchange_rate": 291_000, "credit_sources": {
        "packages": [{"remaining_irt": str(left), "allowed_services": ["api"], "scope_details": {"api": [model]}}
                     for model, left in packages.items()]}}


class Stop(BaseException):
    """Ends the endless loop, like a killed process: nothing in the bot may catch it."""


# ---- on the bot
def msg(user, text=None, photo=None, **extra):
    m = {"chat": {"type": "private", "id": user}, "from": {"id": user}}
    if text:
        m["text"] = text
    if photo:
        m["photo"] = [{"file_id": photo + "_small", "width": 90, "height": 120},
                      {"file_id": photo, "width": 900, "height": 1200}]
    m.update(extra)
    return m


def later(monkeypatch, seconds):
    """Move the clock."""
    now = time.time() + seconds
    monkeypatch.setattr("time.time", lambda: now)


def press(bot, user, data):
    bot.handle({"callback_query": {"id": "q", "from": {"id": user}, "data": data}})


def say(bot, user, text):
    bot.handle({"message": msg(user, text)})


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
    params = bot.api.calls[-1][1]
    paid = {"successful_payment": {"invoice_payload": params["payload"],
                                   "total_amount": params["prices"][0]["amount"],
                                   "telegram_payment_charge_id": charge, "provider_payment_charge_id": "w"}}
    bot.handle({"message": msg(user, **paid)})


def try_on(bot, user=1, person="p1", garment="g1"):
    send_me(bot, person, user)
    send_item(bot, garment, user)


def send(bot, name, user=1):
    """Only the photo, without a button before it."""
    bot.handle({"message": msg(user, photo=name)})


def send_me(bot, name="p1", user=1):
    press(bot, user, "cmd:/me")
    send(bot, name, user)


def send_item(bot, name="g1", user=1):
    press(bot, user, "cmd:/item")
    send(bot, name, user)


def choices(bale, user=1):
    """The data of every button under the last message to this user."""
    rows = [rows for chat, _, rows in bale.sent if chat == user][-1]
    return [b.get("callback_data") for row in rows or [] for b in row]


def go_on(bale):
    """The data of the last "go on with this photo" button."""
    return [b["callback_data"] for _, _, rows in bale.sent for row in rows or [] for b in row
            if b.get("callback_data", "").startswith("anyway:")][-1]


def paying(env):
    bot, bale, ai, db = env
    consent(bot)
    db.grant(1, free=-2)
    top_up(bot, db)
    return bot, bale, ai, db


# ---- on the database alone
def add_shop(db, code, owner, name):
    """A shop whose owner is already known by account."""
    db.add_shop(code, f"98913{abs(owner):07d}", name)
    with db._tx() as c:
        c.execute("UPDATE shops SET owner_id=? WHERE code=?", (db._wallet(c, owner), code))


def paid(db, user, toman=100_000, charge="c1"):
    payload, rial = db.new_order(user, toman)
    return db.pay(charge, payload, user, rial, "t")


def reserve(db, user, free_cap=50, attempts=30, price=25_000):
    return db.reserve(user, free_cap, attempts, price)


def ready(db, user=1):
    db.user(user)
    db.verify_phone(user, f"98912000000{user}")
