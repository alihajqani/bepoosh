"""A door for photos, for a server whose own connections to Cloudflare break after some 30 to 100 KB.

Connections that Cloudflare opens to the server are fine. So the bot sends the gateway (deploy/telegram-gateway.js)
only a short request, and the gateway fetches the photo here, or leaves it here. Only in memory, only with the
secret, and only under an id that is waited for at this moment. nginx passes the requests on (deploy/relay.nginx).
"""
from __future__ import annotations

import hmac
import secrets
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 10 * 1024 * 1024


@dataclass
class Slot:
    url: str
    body: bytes | None = None
    type: str = ""


class Relay:
    def __init__(self, url: str, secret: str, port: int):
        """`url`: the public https address that leads to `port` on this machine."""
        self._url, self._secret = url.rstrip("/"), secret
        self.waiting: dict[str, Slot] = {}  # path -> photo on its way
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._door())
        self.port = self._server.server_port
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @contextmanager
    def offer(self, body: bytes, content_type: str):
        """Hand out `body` at the address this gives, as long as the block runs."""
        with self._slot("/out/", body, content_type) as slot:
            yield slot.url

    def expect(self):
        """A slot whose `body` is filled by whoever posts to its address while the block runs."""
        return self._slot("/in/")

    @contextmanager
    def _slot(self, kind: str, body: bytes | None = None, content_type: str = ""):
        path = kind + secrets.token_urlsafe(24)
        self.waiting[path] = slot = Slot(self._url + path, body, content_type)
        try:
            yield slot
        finally:
            del self.waiting[path]

    def _door(relay):
        class Door(BaseHTTPRequestHandler):
            timeout = 60

            def slot(self, kind: str) -> Slot | None:
                """The slot asked for, or None after answering why not."""
                shown = self.headers.get("X-Gateway-Secret", "")
                if not hmac.compare_digest(shown.encode(), relay._secret.encode()):
                    return self.answer(401)
                found = relay.waiting.get(self.path) if self.path.startswith(kind) else None
                return found or self.answer(404)

            def do_GET(self) -> None:
                slot = self.slot("/out/")
                if slot:
                    self.answer(200, slot.body, slot.type)

            def do_POST(self) -> None:
                slot = self.slot("/in/")
                if not slot:
                    return
                length = self.headers.get("Content-Length", "")
                if not length.isdecimal():
                    return self.answer(411)
                if int(length) > MAX_BODY:
                    return self.answer(413)
                body = self.rfile.read(int(length))
                if len(body) < int(length):
                    return self.answer(400)
                slot.body = body
                self.answer(200)

            def answer(self, status: int, body: bytes = b"", content_type: str = "text/plain") -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass  # an address here is as good as a key while it lasts
        return Door
