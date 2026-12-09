from __future__ import annotations

import hmac
from collections.abc import Mapping

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketClose

MIN_TOKEN_LENGTH = 32
PUBLIC_HTTP_PATHS = frozenset({"/health"})
PUBLIC_HTTP_PREFIX = "/dashboard"
PUBLIC_METHODS = frozenset({"GET", "HEAD"})
WS_AUTH_PROTOCOL = "mlc.bearer"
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


def subprotocol_matches(offered: list[str], token: str) -> bool:
    if WS_AUTH_PROTOCOL not in offered:
        return False
    rest = offered[offered.index(WS_AUTH_PROTOCOL) + 1 :]
    return bool(rest) and hmac.compare_digest(rest[0].encode(), token.encode())


def is_public(scope: Scope) -> bool:
    if scope["type"] != "http":
        return False
    path = scope["path"]
    if path in PUBLIC_HTTP_PATHS:
        return True
    dashboard = path == PUBLIC_HTTP_PREFIX or path.startswith(PUBLIC_HTTP_PREFIX + "/")
    return dashboard and scope["method"] in PUBLIC_METHODS


def accept_with_auth_protocol(send: Send) -> Send:
    async def wrapped(message: Message) -> None:
        if message["type"] == "websocket.accept":
            message = {**message, "subprotocol": WS_AUTH_PROTOCOL}
        await send(message)

    return wrapped


class BearerTokenMiddleware:
    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket") or is_public(scope):
            await self.app(scope, receive, send)
            return
        if bearer_matches(Headers(scope=scope).get("authorization"), self.token):
            await self.app(scope, receive, send)
            return
        if kind == "websocket" and subprotocol_matches(scope.get("subprotocols", []), self.token):
            await self.app(scope, receive, accept_with_auth_protocol(send))
            return
        if kind == "websocket":
            await WebSocketClose(code=POLICY_VIOLATION)(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
        await response(scope, receive, send)
