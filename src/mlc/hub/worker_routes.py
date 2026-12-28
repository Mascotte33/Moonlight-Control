from __future__ import annotations

from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict

from mlc.hub.poll import FleetPoller
from mlc.hub.relay import json_object, relay
from mlc.hub.targets import Worker

COMMAND_TIMEOUT_S = 4.0
LOGS_TIMEOUT_S = 4.0
SCREENSHOT_TIMEOUT_S = 14.0
MAX_LOG_LINES = 200
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}


class PhoneCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmd: Literal["pause", "stop", "estop"]


def add_worker_routes(app: FastAPI, poller: FleetPoller) -> None:
    workers = {worker.name: worker for worker in poller.workers}

    def find(name: str) -> Worker:
        if name not in workers:
            raise HTTPException(404, "unknown worker")
        return workers[name]

    @app.post("/api/worker/command")
    async def command(worker: str, order: PhoneCommand) -> Response:
        content = await relay(
            find(worker),
            "POST",
            "/command",
            auth=poller.auth,
            timeout_s=COMMAND_TIMEOUT_S,
            body={"cmd": order.cmd},
        )
        if not isinstance(json_object(content).get("ok"), bool):
            raise HTTPException(502, "the agent sent a bad command reply")
        return Response(content, media_type="application/json", headers=HEADERS)

    @app.get("/api/worker/logs")
    async def logs(
        worker: str, lines: Annotated[int, Query(ge=1, le=MAX_LOG_LINES)] = MAX_LOG_LINES
    ) -> Response:
        content = await relay(
            find(worker),
            "GET",
            f"/logs?lines={lines}",
            auth=poller.auth,
            timeout_s=LOGS_TIMEOUT_S,
        )
        if not isinstance(json_object(content).get("lines"), list):
            raise HTTPException(502, "the agent sent a bad log reply")
        return Response(content, media_type="application/json", headers=HEADERS)

    @app.get("/api/worker/screenshot")
    async def screenshot(worker: str) -> Response:
        content = await relay(
            find(worker),
            "GET",
            "/screenshot",
            auth=poller.auth,
            timeout_s=SCREENSHOT_TIMEOUT_S,
        )
        if not content.startswith(PNG_SIGNATURE):
            raise HTTPException(502, "the agent did not send a PNG")
        return Response(content, media_type="image/png", headers=HEADERS)
