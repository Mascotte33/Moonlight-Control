from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

SEND_TIMEOUT_S = 5.0
DEFAULT_API = "https://api.telegram.org"

Sender = Callable[[str], None]


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_RefuseRedirects)


class TelegramSender:
    def __init__(
        self, token: str, chat_id: str, api: str = DEFAULT_API, timeout_s: float = SEND_TIMEOUT_S
    ) -> None:
        self._token = token
        self._chat_id = chat_id
        if urlsplit(api).scheme not in ("http", "https"):
            raise ValueError("telegram api must be an http or https URL")
        self._api = api.rstrip("/")
        self._timeout_s = timeout_s

    def __repr__(self) -> str:
        return f"TelegramSender(chat_id={self._chat_id!r}, api={self._api!r})"

    def __call__(self, text: str) -> None:
        body = json.dumps({"chat_id": self._chat_id, "text": text}).encode()
        req = urllib.request.Request(  # noqa: S310 - scheme is checked to be http or https in __init__
            f"{self._api}/bot{self._token}/sendMessage",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _OPENER.open(req, timeout=self._timeout_s) as resp:
            resp.read()


def sender_from_env(env: Mapping[str, str] = os.environ) -> tuple[Sender, str] | None:
    token = env.get("MLC_TELEGRAM_TOKEN", "").strip()
    chat_id = env.get("MLC_TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return None
    return TelegramSender(token, chat_id, env.get("MLC_TELEGRAM_API", DEFAULT_API)), token
