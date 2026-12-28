from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from mlc.agent.auth import POLICY_VIOLATION, PUBLIC_METHODS, bearer_matches

PHONE_PREFIX = "/app"


def is_phone_file(scope: Scope) -> bool:
    path = scope["path"]
    return (
        scope["type"] == "http"
        and scope["method"] in PUBLIC_METHODS
        and (path == PHONE_PREFIX or path.startswith(PHONE_PREFIX + "/"))
    )


class HubTokenMiddleware:
    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if is_phone_file(scope) or bearer_matches(
            Headers(scope=scope).get("authorization"), self.token
        ):
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await WebSocketClose(code=POLICY_VIOLATION)(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
        await response(scope, receive, send)
