import threading
from http.server import HTTPServer

import pytest

from bepoosh.bot import Bot
from bepoosh.config import Config
from bepoosh.db import DB
from helpers import CREDIT, SCRIPT, SEEN, FakeAI, FakeMessenger, Handler, jpeg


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
    bale, ai = FakeMessenger(), FakeAI()
    bale.files = {"p1": jpeg(), "g1": jpeg(color="blue"), "g2": jpeg(color="green")}
    bot = Bot(cfg, bale, db, ai)
    bot.pool = type("Inline", (), {"submit": staticmethod(lambda fn, *a: fn(*a))})()  # run jobs inline
    return bot, bale, ai, db


@pytest.fixture(scope="module")
def server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def reset():
    SEEN.clear(); SCRIPT.clear(); CREDIT.clear()
