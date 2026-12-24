"""The way to Telegram from a server that cannot reach it: a Cloudflare Worker that only this bot may use."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bepoosh.config import load
from bepoosh.messenger import Messenger
from helpers import SCRIPT, SEEN

ROOT = Path(__file__).parent.parent
WORKER = ROOT / "deploy" / "telegram-gateway.js"

RUN = """
const asked = [];
globalThis.fetch = async (url, init) => {
  asked.push({ url, method: init.method, cache: init.cache, headers: [...new Headers(init.headers)],
               body: init.body ? await new Response(init.body).text() : null });
  return new Response("UPSTREAM", { status: 200, headers: { "content-type": "text/plain" } });
};
const worker = (await import(process.argv[1])).default;
const [request, env] = JSON.parse(process.argv[2]);
const { url, ...init } = request;
const reply = await worker.fetch(new Request(url, init), env);
console.log(JSON.stringify({ status: reply.status, text: await reply.text(), headers: [...reply.headers], asked }));
"""


def through(path, method="POST", secret="S", known="S", body=None):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    request = {"url": "https://gate.example" + path, "method": method,
               "headers": {"content-type": "application/json", **({"x-gateway-secret": secret} if secret else {})}}
    if body is not None:
        request["body"] = body
    done = subprocess.run(["node", "--input-type=module", "-e", RUN, WORKER.as_uri(),
                           json.dumps([request, {"GATEWAY_SECRET": known}])],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_call_goes_on_to_telegram_without_the_secret():
    out = through("/bot1:T/sendMessage", body='{"a":1}')
    asked = out["asked"][0]
    assert out["status"] == 200 and out["text"] == "UPSTREAM"
    assert asked["url"] == "https://api.telegram.org/bot1:T/sendMessage" and asked["body"] == '{"a":1}'
    assert dict(asked["headers"]) == {"content-type": "application/json"}


def test_a_customers_photo_is_fetched_and_never_cached():
    out = through("/file/bot1:T/photos/file_1.jpg", "GET")
    assert out["asked"][0]["url"] == "https://api.telegram.org/file/bot1:T/photos/file_1.jpg"
    assert out["asked"][0]["cache"] == "no-store" and dict(out["headers"])["cache-control"] == "no-store"


@pytest.mark.parametrize("path, method, secret, known, status", [
    ("/bot1:T/getMe", "POST", None, "S", 401), ("/bot1:T/getMe", "POST", "wrong", "S", 401),
    ("/bot1:T/getMe", "POST", "undefined", None, 401), ("/bot1:T/getMe", "POST", None, "", 401),
    ("/bot1:T/logOut", "POST", "S", "S", 404), ("/bot1:T/setWebhook", "POST", "S", "S", 404),
    ("/bot1:T/getMe", "GET", "S", "S", 404), ("/file/bot1:T/a.jpg", "POST", "S", "S", 404),
    ("/", "GET", "S", "S", 404), ("/file/bot1:T/../../bot1:T/logOut", "GET", "S", "S", 404)])
def test_anything_else_is_refused_and_telegram_is_not_asked(path, method, secret, known, status):
    out = through(path, method, secret, known)
    assert out["status"] == status and not out["asked"]


def test_every_method_the_bot_uses_on_telegram_is_allowed():
    code = "".join(p.read_text() for p in (ROOT / "bepoosh").rglob("*.py"))
    used = set(re.findall(r'(?:call|_once)\(\s*"(\w+)"', code)) - {"sendInvoice", "answerPreCheckoutQuery"}
    allowed = set(re.search(r"METHODS = new Set\(\[(.*?)\]", WORKER.read_text(), re.S).group(1)
                  .replace('"', "").replace(",", " ").split())
    assert used == allowed


def test_the_bot_shows_the_secret_on_calls_and_downloads(server, monkeypatch):
    client = Messenger("TOK", server, secret="S")
    SCRIPT.append((200, {"ok": True, "result": {"file_path": "photos/1.jpg"}}))
    downloads = []
    monkeypatch.setattr("requests.get", lambda url, **kw: downloads.append(kw["headers"]) or (_ for _ in ()).throw(
        StopIteration))
    with pytest.raises(StopIteration):
        client.download("f")
    assert SEEN[0][1]["X-Gateway-Secret"] == "S" and downloads == [{"X-Gateway-Secret": "S"}]
    SCRIPT.append((200, {"ok": True, "result": {}}))
    Messenger("TOK", server).call("getMe")
    assert "X-Gateway-Secret" not in SEEN[1][1]


def test_the_secret_never_travels_in_the_clear(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_GATEWAY_SECRET", "S")
    monkeypatch.setenv("TELEGRAM_API_BASE", "http://gate.example")
    with pytest.raises(ValueError, match="TELEGRAM_API_BASE"):
        load(str(tmp_path / "none"))
