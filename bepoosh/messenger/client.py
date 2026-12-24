"""Minimal bot API client for Bale (https://docs.bale.ai/) and Telegram, whose API has the same shape."""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests
from urllib3 import exceptions as net

from ..accounts import raw_id
from .relay import Relay

log = logging.getLogger("bepoosh")
MAX_DOWNLOAD = 10 * 1024 * 1024


class MessengerError(Exception):
    """`unknown`: the request may have been carried out, only the answer was lost."""

    def __init__(self, method: str, code: int, description: str, retry_after: int | None = None,
                 unknown: bool = False):
        super().__init__(f"{method}: {code} {description}")
        self.code = code
        self.retry_after = retry_after
        self.unknown = unknown


def never_sent(error: requests.RequestException) -> bool:
    """True if the connection itself failed, so the messenger cannot have seen the request."""
    reason = getattr(error.args[0] if error.args else None, "reason", None)
    return isinstance(reason, (net.NewConnectionError, net.ConnectTimeoutError, net.ProxyError, net.SSLError))


class Messenger:
    """Methods take account ids (see accounts.py); the messenger gets its own plain chat id."""

    def __init__(self, token: str, base: str = "https://tapi.bale.ai", proxy: str = "", secret: str = "",
                 relay: Relay | None = None):
        """`secret`: when `base` is our own gateway (deploy/telegram-gateway.js) and not the messenger itself.

        `relay`: photos do not travel in our requests; the gateway fetches and leaves them there.
        """
        self._relay = relay
        self._portion = 10 if relay else 100  # updates in one answer: a long one would not get through
        self._route = {"proxies": {"http": proxy, "https": proxy} if proxy else None,
                       "headers": {"X-Gateway-Secret": secret} if secret else None}
        self._methods = f"{base}/bot{token}"
        self._files = f"{base}/file/bot{token}"

    def call(self, method: str, files: dict | None = None, timeout: float = 30,
             retries: int = 1, repeat_unknown: bool = True, **params: Any) -> Any:
        """`repeat_unknown=False` for what must not arrive twice when only the answer was lost."""
        params = {k: v for k, v in params.items() if v is not None}
        if "chat_id" in params:
            params["chat_id"] = raw_id(params["chat_id"])
        for attempt in range(retries + 1):
            try:
                return self._once(method, files, timeout, params)
            except MessengerError as error:
                # Retry only when the server is busy or unreachable, never on a refused request.
                if attempt == retries or error.code not in (0, 429, 500, 502, 503, 504):
                    raise
                if error.unknown and not repeat_unknown:
                    raise
                time.sleep(min(error.retry_after or 2, 30))

    def _once(self, method: str, files: dict | None, timeout: float, params: dict) -> Any:
        url = f"{self._methods}/{method}"
        try:
            if files:
                fields = {k: json.dumps(v) if isinstance(v, (dict, list)) else v
                          for k, v in params.items()}
                response = (self._post_by_relay(url, fields, files, timeout) if self._relay else
                            requests.post(url, data=fields, files=files, timeout=timeout, **self._route))
            else:
                response = requests.post(url, json=params, timeout=timeout, **self._route)
        except requests.RequestException as error:
            # "from None": the original message contains the URL, and the URL contains the token.
            raise MessengerError(method, 0, type(error).__name__, unknown=not never_sent(error)) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not body.get("ok"):
            body = body if isinstance(body, dict) else {}
            retry_after = (body.get("parameters") or {}).get("retry_after")
            raise MessengerError(method, body.get("error_code") or response.status_code,
                            str(body.get("description", "no description")), retry_after)
        return body.get("result")

    def _post_by_relay(self, url: str, fields: dict, files: dict, timeout: float) -> requests.Response:
        form = requests.Request("POST", url, data=fields, files=files).prepare()
        with self._relay.offer(form.body, form.headers["Content-Type"]) as address:
            headers = {**self._route["headers"], "X-Body-From": address}
            return requests.post(url, timeout=timeout, **{**self._route, "headers": headers})

    def updates(self, offset: int | None, wait: int = 25) -> list[dict]:
        params = {"limit": self._portion, "timeout": wait}
        if offset:
            params["offset"] = offset
        if self._relay:
            self._portion = 1  # for the next time, if this fails: one very long message may be the reason
        updates = self._once("getUpdates", None, wait + 15, params) or []
        if self._relay:
            self._portion = 10
        return updates

    def send(self, chat_id: int, text: str, buttons: list | None = None, markup: dict | None = None) -> Any:
        """`buttons` = inline keyboard rows; `markup` = any other reply_markup (phone button, keyboard removal)."""
        try:
            return self.call("sendMessage", repeat_unknown=False, chat_id=chat_id, text=text,
                             reply_markup=markup or ({"inline_keyboard": buttons} if buttons else None))
        except MessengerError as error:
            if not error.unknown:
                raise
            log.warning("message to %s probably arrived, its answer was lost", chat_id)

    def invoice(self, **params: Any) -> Any:
        return self.call("sendInvoice", repeat_unknown=False, **params)

    def send_photo(self, chat_id: int, photo: bytes, caption: str | None, buttons: list | None = None,
                   once: bool = False) -> Any:
        """`once`: rather fail than arrive twice when only the answer was lost."""
        return self.call("sendPhoto", files={"photo": ("result.jpg", photo, "image/jpeg")},
                         timeout=90, retries=2, repeat_unknown=not once, chat_id=chat_id, caption=caption,
                         reply_markup={"inline_keyboard": buttons} if buttons else None)

    def download(self, file_id: str) -> bytes:
        path = self.call("getFile", file_id=file_id)["file_path"]
        if self._relay:
            return self._download_by_relay(path)
        try:
            with requests.get(f"{self._files}/{path}", stream=True, timeout=60, **self._route) as response:
                if response.status_code != 200:
                    raise MessengerError("download", response.status_code, "file not available")
                data = bytearray()
                for chunk in response.iter_content(65536):
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        raise MessengerError("download", 413, "file too large")
                return bytes(data)
        except requests.RequestException as error:
            raise MessengerError("download", 0, type(error).__name__) from None

    def _download_by_relay(self, path: str) -> bytes:
        with self._relay.expect() as slot:
            headers = {**self._route["headers"], "X-Deliver-To": slot.url}
            try:
                response = requests.get(f"{self._files}/{path}", timeout=60, **{**self._route, "headers": headers})
            except requests.RequestException as error:
                raise MessengerError("download", 0, type(error).__name__) from None
            if response.status_code != 200:
                raise MessengerError("download", response.status_code, "file not available")
            if slot.body is None:
                raise MessengerError("download", 502, "the gateway did not leave the photo: is its code up to date?")
            return slot.body
