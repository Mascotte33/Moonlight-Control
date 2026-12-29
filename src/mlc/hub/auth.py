from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from mlc.agent.auth import POLICY_VIOLATION, PUBLIC_METHODS, bearer_matches

PHONE_PREFIX = "/app"
ALERT_PATH = "/api/alertmanager"
PROXY_HEADERS = ("forwarded", "x-forwarded-", "tailscale-")


def is_phone_file(scope: Scope) -> bool:
    path = scope["path"]
    return (
        scope["type"] == "http"
        and scope["method"] in PUBLIC_METHODS
        and (path == PHONE_PREFIX or path.startswith(PHONE_PREFIX + "/"))
    )


def is_direct_local(scope: Scope) -> bool:
    client = scope.get("client")
    return (
        client is not None
        and client[0] == "127.0.0.1"
        and not any(name.startswith(PROXY_HEADERS) for name in Headers(scope=scope))
    )


class HubTokenMiddleware:
    def __init__(self, app: ASGIApp, token: str, alert_secret: str | None = None) -> None:
        self.app = app
        self.token = token
        self.alert_secret = alert_secret

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        token = self.token
        if kind == "http" and scope["path"] == ALERT_PATH and self.alert_secret is not None:
            if not is_direct_local(scope):
                response = JSONResponse({"detail": "only from this computer"}, status_code=403)
                await response(scope, receive, send)
                return
            token = self.alert_secret
        if is_phone_file(scope) or bearer_matches(Headers(scope=scope).get("authorization"), token):
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await WebSocketClose(code=POLICY_VIOLATION)(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )
        await response(scope, receive, send)
