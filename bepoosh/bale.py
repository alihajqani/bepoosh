"""Minimal bot API client for Bale (https://docs.bale.ai/) and Telegram, whose API has the same shape."""
from __future__ import annotations

import json
import time
from typing import Any

import requests

from .accounts import raw_id

MAX_DOWNLOAD = 10 * 1024 * 1024


class BaleError(Exception):
    def __init__(self, method: str, code: int, description: str, retry_after: int | None = None):
        super().__init__(f"{method}: {code} {description}")
        self.code = code
        self.retry_after = retry_after


class Bale:
    """Methods take account ids (see accounts.py); the messenger gets its own plain chat id."""

    def __init__(self, token: str, base: str = "https://tapi.bale.ai", proxy: str = ""):
        self._proxies = {"http": proxy, "https": proxy} if proxy else None
        self._methods = f"{base}/bot{token}"
        self._files = f"{base}/file/bot{token}"

    def call(self, method: str, files: dict | None = None, timeout: float = 30,
             retries: int = 1, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        if "chat_id" in params:
            params["chat_id"] = raw_id(params["chat_id"])
        for attempt in range(retries + 1):
            try:
                return self._once(method, files, timeout, params)
            except BaleError as error:
                # Retry only when the server is busy or unreachable, never on a refused request.
                if attempt == retries or error.code not in (0, 429, 500, 502, 503, 504):
                    raise
                time.sleep(min(error.retry_after or 2, 30))

    def _once(self, method: str, files: dict | None, timeout: float, params: dict) -> Any:
        url = f"{self._methods}/{method}"
        try:
            if files:
                fields = {k: json.dumps(v) if isinstance(v, (dict, list)) else v
                          for k, v in params.items()}
                response = requests.post(url, data=fields, files=files, timeout=timeout, proxies=self._proxies)
            else:
                response = requests.post(url, json=params, timeout=timeout, proxies=self._proxies)
        except requests.RequestException as error:
            # "from None": the original message contains the URL, and the URL contains the token.
            raise BaleError(method, 0, type(error).__name__) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not body.get("ok"):
            body = body if isinstance(body, dict) else {}
            retry_after = (body.get("parameters") or {}).get("retry_after")
            raise BaleError(method, body.get("error_code") or response.status_code,
                            str(body.get("description", "no description")), retry_after)
        return body.get("result")

    def updates(self, offset: int | None, wait: int = 25) -> list[dict]:
        params = {"limit": 100, "timeout": wait}
        if offset:
            params["offset"] = offset
        return self._once("getUpdates", None, wait + 15, params) or []

    def send(self, chat_id: int, text: str, buttons: list | None = None, markup: dict | None = None) -> Any:
        """`buttons` = inline keyboard rows; `markup` = any other reply_markup (phone button, keyboard removal)."""
        return self.call("sendMessage", chat_id=chat_id, text=text,
                         reply_markup=markup or ({"inline_keyboard": buttons} if buttons else None))

    def send_photo(self, chat_id: int, photo: bytes, caption: str | None, buttons: list | None = None) -> Any:
        return self.call("sendPhoto", files={"photo": ("result.jpg", photo, "image/jpeg")},
                         timeout=90, retries=2, chat_id=chat_id, caption=caption,
                         reply_markup={"inline_keyboard": buttons} if buttons else None)

    def download(self, file_id: str) -> bytes:
        path = self.call("getFile", file_id=file_id)["file_path"]
        try:
            with requests.get(f"{self._files}/{path}", stream=True, timeout=60, proxies=self._proxies) as response:
                if response.status_code != 200:
                    raise BaleError("download", response.status_code, "file not available")
                data = bytearray()
                for chunk in response.iter_content(65536):
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        raise BaleError("download", 413, "file too large")
                return bytes(data)
        except requests.RequestException as error:
            raise BaleError("download", 0, type(error).__name__) from None
