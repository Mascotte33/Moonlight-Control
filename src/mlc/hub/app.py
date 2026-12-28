from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI

from mlc.agent.auth import TokenError, load_token
from mlc.hub.alert_route import add_alert_route
from mlc.hub.auth import HubTokenMiddleware
from mlc.hub.bind import HubBindError, hub_bind_host
from mlc.hub.phone_route import add_phone
from mlc.hub.poll import DEFAULT_TIMEOUT_S, FleetPoller, agent_timeout
from mlc.hub.push_config import Push, load_push
from mlc.hub.push_routes import add_push_routes
from mlc.hub.targets import DEFAULT_TARGETS, TargetsError, load_workers
from mlc.hub.token import HubTokenError, load_hub_token
from mlc.hub.worker_routes import add_worker_routes

DEFAULT_PORT = 8788


def create_app(poller: FleetPoller, *, hub_token: str, push: Push | None = None) -> FastAPI:
    app = FastAPI(
        title="Moonlight Control hub",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        HubTokenMiddleware, token=hub_token, alert_secret=push.alert_secret if push else None
    )

    @app.get("/api/fleet")
    async def fleet() -> dict:
        return {"workers": await poller.fleet()}

    add_worker_routes(app, poller)
    if push:
        add_push_routes(app, push.sender)
        add_alert_route(app, push.sender)
    add_phone(app)
    return app


def main() -> None:  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    # httpx logs full URLs at INFO, and a push endpoint URL is a secret.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        host = hub_bind_host(os.environ.get("MLC_HUB_BIND", "127.0.0.1"))
        hub_token = load_hub_token(os.environ.get("MLC_HUB_TOKEN_FILE"))
        agent_token = load_token(os.environ)
        if hub_token == agent_token:
            raise HubTokenError("the hub token must differ from the agent token MLC_TOKEN")
        timeout_s = agent_timeout(os.environ.get("MLC_HUB_AGENT_TIMEOUT", str(DEFAULT_TIMEOUT_S)))
        workers = load_workers(Path(os.environ.get("MLC_HUB_TARGETS", str(DEFAULT_TARGETS))))
        push = load_push(os.environ, (hub_token, agent_token))
        port = int(os.environ.get("MLC_HUB_PORT", str(DEFAULT_PORT)))
    except (HubBindError, HubTokenError, TokenError, TargetsError, ValueError) as exc:
        raise SystemExit(f"mlc-hub: {exc}") from exc
    import uvicorn

    app = create_app(FleetPoller(workers, agent_token, timeout_s), hub_token=hub_token, push=push)
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=3)
