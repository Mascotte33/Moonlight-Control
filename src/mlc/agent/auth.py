from __future__ import annotations

import hmac
from collections.abc import Mapping

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

MIN_TOKEN_LENGTH = 32
PUBLIC_HTTP_PATHS = frozenset({"/health"})
POLICY_VIOLATION = 1008


class TokenError(ValueError):
    pass


def load_token(env: Mapping[str, str]) -> str:
    token = env.get("MLC_TOKEN", "")
    if not token:
        raise TokenError("MLC_TOKEN is not set; generate one with `openssl rand -hex 32`")
    if len(token) < MIN_TOKEN_LENGTH:
        raise TokenError(
            f"MLC_TOKEN is too short ({len(token)} chars); it needs at least {MIN_TOKEN_LENGTH}"
        )
    if not token.isascii() or any(c.isspace() for c in token):
        raise TokenError("MLC_TOKEN must be ASCII without spaces")
    return token


def bearer_matches(header: str | None, token: str) -> bool:
    scheme, _, presented = (header or "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(presented.strip().encode(), token.encode())


class BearerTokenMiddleware:
    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        public = kind == "http" and scope["path"] in PUBLIC_HTTP_PATHS
        if kind not in ("http", "websocket") or public:
            await self.app(scope, receive, send)
            return
        if bearer_matches(Headers(scope=scope).get("authorization"), self.token):
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await WebSocketClose(code=POLICY_VIOLATION)(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
        await response(scope, receive, send)
