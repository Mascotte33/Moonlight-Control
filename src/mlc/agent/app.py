from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from mlc.agent.alert_sender import Sender, sender_from_env
from mlc.agent.alert_watcher import AlertDispatcher, AlertWatcher
from mlc.agent.auth import BearerTokenMiddleware, TokenError, load_token
from mlc.agent.bind import BindAddressError, allowed_bind_host
from mlc.agent.bot_socket import BotSocket
from mlc.agent.bounded_read import BoundedRead
from mlc.agent.command import command_router
from mlc.agent.dashboard_route import mount_dashboard
from mlc.agent.logs import log_file_from_env, logs_router
from mlc.agent.metrics import metrics_router
from mlc.agent.screenshot import Capture, capture_screen, screenshot_router
from mlc.agent.state_ws import state_ws_router
from mlc.contract import ContractError, validate
from mlc.sim.fake_bot import default_runtime_dir

STALE_AFTER_S = 5.0
STATE_READ_TIMEOUT_S = 1.0
GRACEFUL_SHUTDOWN_S = 3


def create_app(
    state_file: Path | None = None,
    alert_sender: tuple[Sender, str] | None = None,
    alert_interval_s: float = 1.0,
    *,
    token: str,
    command_endpoint: str | None = None,
    command_timeout_s: float = 2.0,
    stream_interval_s: float = 0.1,
    stream_send_timeout_s: float = 5.0,
    log_file: Path | None = None,
    screenshot_capture: Capture = capture_screen,
    state_read_timeout_s: float = STATE_READ_TIMEOUT_S,
) -> FastAPI:
    path = state_file or default_runtime_dir() / "state.json"
    endpoint = command_endpoint or f"ipc://{default_runtime_dir()}/command"

    def read_state_file() -> tuple[dict | None, str]:
        try:
            snap = validate("state", json.loads(path.read_text()))
        except FileNotFoundError:
            return None, "no_bot"
        except (ValueError, ContractError):
            return None, "invalid"
        if time.time() - snap["ts"] > STALE_AFTER_S:
            return snap, "stale"
        return snap, "ok"

    read_state = BoundedRead(read_state_file, state_read_timeout_s, (None, "unreadable"))

    def state_payload() -> dict:
        snap, status = read_state()
        return {"status": status, "snapshot": snap}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if alert_sender is None:
            yield
            return
        sender, secret = alert_sender
        watcher = AlertWatcher(
            read_state, AlertDispatcher(sender, secret), interval_s=alert_interval_s
        )
        watcher.start()
        try:
            yield
        finally:
            watcher.stop()

    app = FastAPI(title="Moonlight Control agent", version="0.1.0", lifespan=lifespan)
    app.add_middleware(BearerTokenMiddleware, token=token)
    app.include_router(command_router(BotSocket(endpoint, command_timeout_s)))
    app.include_router(logs_router(log_file))
    app.include_router(metrics_router(read_state))
    app.include_router(screenshot_router(screenshot_capture))
    app.include_router(state_ws_router(state_payload, stream_interval_s, stream_send_timeout_s))
    mount_dashboard(app)

    @app.get("/health")
    def health() -> dict:
        _, status = read_state()
        return {"agent": "ok", "bot": status}

    @app.get("/state")
    def state() -> dict:
        return state_payload()

    return app


def serve(app: FastAPI, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S)


def main() -> None:  # pragma: no cover
    try:
        host = allowed_bind_host(os.environ.get("MLC_BIND", "127.0.0.1"))
    except BindAddressError as exc:
        raise SystemExit(f"mlc-agent: {exc}") from exc
    try:
        token = load_token(os.environ)
    except TokenError as exc:
        raise SystemExit(f"mlc-agent: {exc}") from exc
    state_file = os.environ.get("MLC_STATE_FILE")
    try:
        alert_sender = sender_from_env()
    except ValueError as exc:
        raise SystemExit(f"mlc-agent: {exc}") from exc
    logging.basicConfig(level=logging.INFO)
    app = create_app(
        Path(state_file) if state_file else None,
        alert_sender,
        token=token,
        command_endpoint=os.environ.get("MLC_COMMAND_ENDPOINT"),
        log_file=log_file_from_env(os.environ),
    )
    serve(app, host, int(os.environ.get("MLC_PORT", "8787")))
