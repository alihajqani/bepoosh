import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PIL import Image

from bepoosh.ai import Cost, TryOn, Verdict
from bepoosh.bale import BaleError
from bepoosh.bot import Bot
from bepoosh.config import Config
from bepoosh.db import DB


def jpeg(size=(600, 800), color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class FakeBale:
    def __init__(self):
        self.sent, self.photos, self.calls, self.files = [], [], [], {}
        self.markups = []
        self.photo_error = None

    def send(self, chat_id, text, buttons=None, markup=None):
        self.sent.append((chat_id, text, buttons))
        self.markups.append((chat_id, markup))

    def send_photo(self, chat_id, photo, caption, buttons=None):
        if self.photo_error:
            raise self.photo_error
        self.photos.append((chat_id, photo))

    def call(self, method, **params):
        self.calls.append((method, params))

    def invoice(self, **params):
        return self.call("sendInvoice", **params)

    def download(self, file_id):
        if file_id not in self.files:
            raise BaleError("download", 404, "gone")
        return self.files[file_id]

    def texts(self, chat_id=None):
        return [t for c, t, _ in self.sent if chat_id in (None, c)]


class FakeAI:
    def __init__(self):
        self.verdict, self.error = Verdict(cost=Cost(0.0006, 190)), None
        self.result = TryOn(b"RESULT", Cost(0.0347, 10_084))
        self.checked = 0
        self.made = 0
        self.flaw_list = []  # what the quality check finds in each picture; empty = all good
        self.flaw_cost = Cost()

    def check(self, person, garment):
        self.checked += 1
        if self.error:
            raise self.error
        return self.verdict

    def try_on(self, person, garment, body_width=None, item=None):
        self.asked_width, self.asked_item = body_width, item
        if self.error:
            raise self.error
        self.made += 1
        return self.result

    def flaws(self, person, picture, garment, body_width=None):
        self.compared_with = garment
        return (self.flaw_list.pop(0) if self.flaw_list else []), self.flaw_cost


@pytest.fixture(autouse=True)
def no_proxy_from_this_computer(monkeypatch):
    """A VPN proxy in the shell would otherwise stand between the tests and their local servers."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")


@pytest.fixture
def cfg():
    return Config(wallet_token="WALLET-TEST-1", admin_id=999, price_toman=25_000,
                  topups=(50_000, 100_000), free_trials=2, daily_free_limit=50, daily_user_attempts=30)


@pytest.fixture
def db():
    return DB(":memory:", free_trials=2)


@pytest.fixture
def env(cfg, db):
    bale, ai = FakeBale(), FakeAI()
    bale.files = {"p1": jpeg(), "g1": jpeg(color="blue"), "g2": jpeg(color="green")}
    bot = Bot(cfg, bale, db, ai)
    bot.pool = type("Inline", (), {"submit": staticmethod(lambda fn, *a: fn(*a))})()  # run jobs inline
    return bot, bale, ai, db


def msg(user, text=None, photo=None, **extra):
    m = {"chat": {"type": "private", "id": user}, "from": {"id": user}}
    if text:
        m["text"] = text
    if photo:
        m["photo"] = [{"file_id": photo + "_small", "width": 90, "height": 120},
                      {"file_id": photo, "width": 900, "height": 1200}]
    m.update(extra)
    return m
