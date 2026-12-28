from __future__ import annotations

import json
import logging

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError

from mlc.hub.alert_message import Alert
from mlc.hub.auth import ALERT_PATH
from mlc.hub.push_sender import PushSender

log = logging.getLogger("mlc.hub.push")

MAX_BODY = 1024 * 1024


async def read_body(request: Request) -> bytes:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(413, "body too large")
    return body


def add_alert_route(app: FastAPI, sender: PushSender) -> None:
    @app.post(ALERT_PATH)
    async def alertmanager(request: Request) -> dict:
        try:
            data = json.loads(await read_body(request))
        except (ValueError, RecursionError) as exc:
            raise HTTPException(422, "not JSON") from exc
        rows = data.get("alerts") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise HTTPException(422, "alerts must be a list")
        alerts = []
        for index, row in enumerate(rows):
            try:
                alerts.append(Alert.model_validate(row))
            except ValidationError:
                log.warning("skipped malformed alert %d", index)
        if not await sender.send(alerts):
            raise HTTPException(503, "not every phone got the alert")
        if len(alerts) < len(rows):
            raise HTTPException(422, "some alerts were malformed")
        return {"ok": True}
