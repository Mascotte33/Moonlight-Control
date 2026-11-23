"""Laptop agent (phase 3 skeleton): read-only health and state from the bot's state file.

Control endpoints, WebSocket and auth arrive in phase 3.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from fastapi import FastAPI

from mlc.agent.bind import BindAddressError, allowed_bind_host
from mlc.contract import ContractError, validate
from mlc.sim.fake_bot import default_runtime_dir

STALE_AFTER_S = 5.0


def create_app(state_file: Path | None = None) -> FastAPI:
    path = state_file or default_runtime_dir() / "state.json"
    app = FastAPI(title="Moonlight Control agent", version="0.1.0")

    def read_state() -> tuple[dict | None, str]:
        try:
            snap = validate("state", json.loads(path.read_text()))
        except FileNotFoundError:
            return None, "no_bot"
        except (ValueError, ContractError):
            return None, "invalid"
        if time.time() - snap["ts"] > STALE_AFTER_S:
            return snap, "stale"
        return snap, "ok"

    @app.get("/health")
    def health() -> dict:
        _, status = read_state()
        return {"agent": "ok", "bot": status}

    @app.get("/state")
    def state() -> dict:
        snap, status = read_state()
        return {"status": status, "snapshot": snap}

    return app


def main() -> None:  # pragma: no cover
    import uvicorn

    try:
        host = allowed_bind_host(os.environ.get("MLC_BIND", "127.0.0.1"))
    except BindAddressError as exc:
        raise SystemExit(f"mlc-agent: {exc}") from exc
    state_file = os.environ.get("MLC_STATE_FILE")
    app = create_app(Path(state_file) if state_file else None)
    uvicorn.run(app, host=host, port=int(os.environ.get("MLC_PORT", "8787")))
