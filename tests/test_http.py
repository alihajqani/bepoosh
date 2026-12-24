"""Real HTTP round-trips against a throw-away local server (no internet, no keys)."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from bepoosh.ai import Cost, Provider, ProviderError, RateLimit
from bepoosh.bale import Bale, BaleError
from conftest import jpeg

SEEN, SCRIPT = [], []


class Handler(BaseHTTPRequestHandler):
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

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def reset():
    SEEN.clear(); SCRIPT.clear()


def image_reply(raw=b"IMG"):
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    return {"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]}


def test_try_on_request_shape(server):
    SCRIPT.append((200, image_reply(b"OUT")))
    out = Provider("KEY", server, "img-model", "vis-model").try_on(jpeg(), jpeg())
    path, headers, body = SEEN[0]
    sent = json.loads(body)
    assert out.image == b"OUT" and path == "/chat/completions"
    assert headers["Authorization"] == "Bearer KEY"
    assert sent["model"] == "img-model" and sent["modalities"] == ["image", "text"]
    parts = sent["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url", "image_url"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_account_errors_are_not_retried(server):
    SCRIPT.append((402, {"error": "no credit"}))
    with pytest.raises(ProviderError) as e:
        Provider("K", server, "m", "v").try_on(jpeg(), jpeg())
    assert e.value.kind == "account" and len(SEEN) == 1


def test_rate_limit_is_retried_once(server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    SCRIPT.extend([(429, {}), (200, image_reply())])
    assert Provider("K", server, "m", "v").try_on(jpeg(), jpeg()).image == b"IMG"
    assert len(SEEN) == 2


def test_bale_json_and_multipart_and_errors(server):
    bale = Bale("TOK", server)
    SCRIPT.append((200, {"ok": True, "result": {"id": 1}}))
    assert bale.send(5, "hi", [[{"text": "a", "callback_data": "b"}]]) == {"id": 1}
    path, _, body = SEEN[0]
    assert path == "/botTOK/sendMessage"
    assert json.loads(body)["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "b"

    SCRIPT.append((200, {"ok": True, "result": {}}))
    bale.send_photo(5, b"JPEGDATA", None, [[{"text": "a", "callback_data": "b"}]])
    _, headers, body = SEEN[1]
    assert headers["Content-Type"].startswith("multipart/form-data") and b"JPEGDATA" in body
    assert b'name="photo"' in body and b'"inline_keyboard"' in body and b"caption" not in body

    SCRIPT.append((400, {"ok": False, "error_code": 400, "description": "bad"}))
    with pytest.raises(BaleError) as e:
        bale.send(5, "x")
    assert e.value.code == 400 and len(SEEN) == 3  # 400 is not retried


def test_token_never_appears_in_network_errors():
    with pytest.raises(BaleError) as e:
        Bale("SECRET-TOKEN", "http://127.0.0.1:9").call("getMe", retries=0, timeout=2)
    assert "SECRET-TOKEN" not in str(e.value) and "SECRET-TOKEN" not in repr(e.value.__cause__)


def test_cost_comes_back_with_the_image_and_the_check(server):
    cost = {"estimated_cost": {"unit": "0.03", "irt": 9000.4}}
    SCRIPT.append((200, {**image_reply(), **cost}))
    assert Provider("K", server, "m", "v").try_on(jpeg(), jpeg()).cost == Cost(0.03, 9000)
    check = {"choices": [{"message": {"content": '{"person":"ok","garment":"ok"}'}}],
             "estimated_cost": {"unit": "0.0006", "irt": 190.0}}
    SCRIPT.append((200, check))
    verdict = Provider("K", server, "m", "v").check(jpeg(), jpeg())
    assert verdict.ok and verdict.cost == Cost(0.0006, 190)


def test_rate_limit_spaces_requests_in_a_window(monkeypatch):
    now = [1000.0]
    slept = []
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    limit = RateLimit(2)
    for _ in range(3):
        limit.wait()
    assert len(slept) == 1 and 59 <= slept[0] <= 60  # the third call waited for the window to pass
    RateLimit(0).wait()  # 0 = no limit, returns at once


def test_telegram_accounts_are_sent_with_the_plain_chat_id(server):
    from bepoosh.accounts import TELEGRAM, account_id
    client, chat = Bale("TOK", server), account_id(TELEGRAM, 70)
    SCRIPT.extend([(200, {"ok": True, "result": {}})] * 3)
    client.send(chat, "hi")
    client.call("sendChatAction", chat_id=chat, action="typing")
    client.send_photo(chat, b"JPEG", None)
    assert [json.loads(SEEN[i][2])["chat_id"] for i in (0, 1)] == [70, 70]
    assert b'name="chat_id"\r\n\r\n70\r\n' in SEEN[2][2]


def test_proxy_is_used_for_calls_and_downloads(server):
    client = Bale("TOK", "http://telegram.invalid", proxy=server)  # only the proxy can answer for this host
    SCRIPT.append((200, {"ok": True, "result": {"id": 1}}))
    assert client.call("getMe") == {"id": 1}
    assert SEEN[0][0] == "http://telegram.invalid/botTOK/getMe"


@pytest.fixture
def deaf():
    """A messenger that receives every request but whose answers are lost on the way."""
    seen = []

    class Deaf(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.path.rsplit("/", 1)[1])
            self.close_connection = True  # hang up without a word

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Deaf)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield Bale("T", f"http://127.0.0.1:{httpd.server_port}"), seen
    httpd.shutdown()


def test_message_whose_answer_is_lost_is_not_sent_twice(deaf, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client, seen = deaf
    client.send(1, "hi")  # most likely delivered: not an error for the caller
    assert seen == ["sendMessage"]


def test_invoice_whose_answer_is_lost_is_not_sent_twice(deaf, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client, seen = deaf
    with pytest.raises(BaleError) as e:
        client.invoice(chat_id=1, title="t")
    assert seen == ["sendInvoice"] and e.value.unknown


def test_result_photo_is_sent_again_because_a_missing_one_costs_the_user(deaf, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client, seen = deaf
    with pytest.raises(BaleError):
        client.send_photo(1, b"JPEG", None)
    assert seen == ["sendPhoto"] * 3


def test_message_that_never_left_is_tried_again(monkeypatch):
    pauses = []
    monkeypatch.setattr("time.sleep", pauses.append)
    with pytest.raises(BaleError) as e:
        Bale("T", "http://127.0.0.1:9").send(1, "hi")  # nothing listens there
    assert len(pauses) == 1 and not e.value.unknown
