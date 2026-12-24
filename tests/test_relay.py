"""Photos the other way round: the server cannot push or pull much through Cloudflare, so the Worker comes for them.

The real Worker runs in Node between the bot's client and a pretend Telegram.
"""
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from bepoosh.config import load
from bepoosh.messenger import Messenger, MessengerError
from bepoosh.messenger.relay import MAX_BODY, Relay
from test_gateway import WORKER

BIG = bytes(range(256)) * 4000  # 1 MB
RELAY = "https://files.example"
NODE = """
import http from "node:http";
const [file, telegram, relay] = process.argv.slice(1);
const real = globalThis.fetch;
globalThis.fetch = async (url, init) => real(
  String(url).replace("https://api.telegram.org", telegram).replace("https://files.example", relay),
  // whole, because the pretend Telegram does not read a body that comes in chunks
  init.body ? { ...init, body: await new Response(init.body).arrayBuffer() } : init);
const worker = (await import(file)).default;
const server = http.createServer(async (req, res) => {
  const parts = []; for await (const part of req) parts.push(part);
  const body = Buffer.concat(parts);
  const asked = new Request("https://tg.example" + req.url, {
    method: req.method, headers: req.headers, body: req.method === "POST" ? body : undefined });
  const reply = await worker.fetch(asked, { GATEWAY_SECRET: "S" });
  res.writeHead(reply.status, { "content-type": reply.headers.get("content-type") ?? "text/plain",
                                "x-sizes": `${body.length}` });
  res.end(Buffer.from(await reply.arrayBuffer()));
});
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
"""


class Telegram(BaseHTTPRequestHandler):
    seen = []

    def answer(self, status, data):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.seen.append((self.path, dict(self.headers), body))
        self.answer(200, json.dumps({"ok": True, "result": {"message_id": 7, "file_path": "photos/1.jpg"}}).encode())

    def do_GET(self):
        self.answer(*((200, BIG) if self.path.endswith("/photos/1.jpg") else (404, b"{}")))

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def world():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    telegram = ThreadingHTTPServer(("127.0.0.1", 0), Telegram)
    threading.Thread(target=telegram.serve_forever, daemon=True).start()
    relay = Relay(RELAY, "S", 0)
    node = subprocess.Popen(["node", "--input-type=module", "-e", NODE, WORKER.as_uri(),
                             f"http://127.0.0.1:{telegram.server_port}", f"http://127.0.0.1:{relay.port}"],
                            stdout=subprocess.PIPE, text=True)
    yield f"http://127.0.0.1:{int(node.stdout.readline())}", relay
    node.kill()
    telegram.shutdown()


@pytest.fixture
def client(world, monkeypatch):
    Telegram.seen.clear()
    monkeypatch.setattr("time.sleep", lambda s: None)
    return Messenger("1:T", world[0], secret="S", relay=world[1])


def test_a_photo_reaches_telegram_whole_while_the_request_stays_small(client, monkeypatch):
    sizes, real = [], requests.post

    def post(*a, **kw):
        reply = real(*a, **kw)
        sizes.append(int(reply.headers["x-sizes"]))
        return reply
    monkeypatch.setattr("requests.post", post)
    assert client.send_photo(5, BIG, "سلام", [[{"text": "a", "callback_data": "b"}]])["message_id"] == 7
    path, headers, body = Telegram.seen[0]
    assert path == "/bot1:T/sendPhoto" and headers["content-type"].startswith("multipart/form-data")
    assert BIG in body and "سلام".encode() in body and b'"inline_keyboard"' in body
    assert sizes == [0] and "x-gateway-secret" not in {h.lower() for h in headers}


def test_a_photo_comes_from_telegram_whole(client):
    assert client.download("f") == BIG


def test_nothing_is_kept_after_the_transfer(client, world):
    client.send_photo(5, BIG, None)
    client.download("f")
    assert not world[1].waiting


def test_a_file_telegram_no_longer_has_is_still_404(client, monkeypatch):
    monkeypatch.setattr(client, "call", lambda *a, **kw: {"file_path": "photos/gone.jpg"})
    with pytest.raises(MessengerError) as e:
        client.download("f")
    assert e.value.code == 404  # the bot then asks for the photo again


def test_a_photo_that_cannot_be_delivered_is_an_outage_not_a_missing_file(client, world, monkeypatch):
    monkeypatch.setattr("bepoosh.messenger.relay.MAX_BODY", 10)
    with pytest.raises(MessengerError) as e:
        client.download("f")
    assert e.value.code == 502 and not world[1].waiting


def test_telegram_is_not_asked_when_the_photo_did_not_come(client, world, monkeypatch):
    monkeypatch.setattr(world[1], "_url", "https://files.example/nowhere")
    with pytest.raises(MessengerError) as e:
        client.send_photo(5, BIG, None)
    assert e.value.code == 502 and not Telegram.seen


def test_short_messages_do_not_use_the_relay(client, world, monkeypatch):
    monkeypatch.setattr(world[1], "offer", None)
    client.send(5, "hi")
    assert json.loads(Telegram.seen[0][2])["text"] == "hi"


@pytest.mark.parametrize("header", ["x-body-from", "x-deliver-to"])
@pytest.mark.parametrize("url", ["https://evil.test/out/1", "http://files.example/out/1", "https://notexample/out/1", "x"])
def test_the_worker_shows_the_secret_only_to_our_own_domain(world, header, url):
    Telegram.seen.clear()
    get = header == "x-deliver-to"
    path = "/file/bot1:T/photos/1.jpg" if get else "/bot1:T/sendPhoto"
    reply = requests.request("GET" if get else "POST", world[0] + path, headers={"x-gateway-secret": "S", header: url})
    assert reply.status_code == 400 and not Telegram.seen


# ---- the door on the server

def test_the_door_opens_only_with_the_secret_and_a_known_id(world):
    relay, S = world[1], {"X-Gateway-Secret": "S"}
    door = f"http://127.0.0.1:{relay.port}"
    with relay.offer(b"PHOTO", "image/jpeg") as url, relay.expect() as slot:
        out, into = door + url.removeprefix(RELAY), door + slot.url.removeprefix(RELAY)
        assert requests.get(out).status_code == requests.get(out, headers={"X-Gateway-Secret": "x"}).status_code == 401
        assert requests.post(into, data=b"x").status_code == 401 and slot.body is None
        assert requests.get(into, headers=S).status_code == requests.post(out, data=b"x", headers=S).status_code == 404
        assert requests.get(door + "/out/guess", headers=S).status_code == 404
        good = requests.get(out, headers=S)
        assert good.content == b"PHOTO" and good.headers["Cache-Control"] == "no-store"
        assert requests.post(into, data=iter([b"no", b"length"]), headers=S).status_code == 411
        assert requests.post(into, data=b"NEW", headers=S).status_code == 200 and slot.body == b"NEW"
    assert requests.get(out, headers=S).status_code == 404 and MAX_BODY == 10 * 1024 * 1024


# ---- receiving updates through a line that breaks on long answers

def test_updates_come_in_small_portions_and_one_by_one_after_a_failure(client, monkeypatch):
    asked, broken = [], [False, True, False, False]

    def once(method, files, timeout, params):
        asked.append(params["limit"])
        if broken.pop(0):
            raise MessengerError(method, 0, "ConnectionError")
        return []
    monkeypatch.setattr(client, "_once", once)
    client.updates(None)
    with pytest.raises(MessengerError):
        client.updates(None)
    client.updates(None)
    client.updates(None)
    assert asked == [10, 10, 1, 10]


@pytest.mark.parametrize("url, secret", [("http://files.example", "S"), ("https://files.example", "")])
def test_the_relay_needs_https_and_a_secret(monkeypatch, tmp_path, url, secret):
    monkeypatch.setenv("TELEGRAM_RELAY_URL", url)
    monkeypatch.setenv("TELEGRAM_API_BASE", "https://tg.example")
    monkeypatch.setenv("TELEGRAM_GATEWAY_SECRET", secret)
    with pytest.raises(ValueError, match="TELEGRAM_RELAY_URL"):
        load(str(tmp_path / "none"))
