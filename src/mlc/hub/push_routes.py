from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from mlc.hub.push_sender import PushSender
from mlc.hub.subscription import Subscription
from mlc.hub.subscriptions import TooManySubscriptions

log = logging.getLogger("mlc.hub.push")


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=2048)


def add_push_routes(app: FastAPI, sender: PushSender) -> None:
    store = sender.subscriptions

    @app.get("/api/push/key")
    async def key() -> dict:
        return {"key": sender.key.public}

    @app.post("/api/push/subscribe", status_code=201)
    async def subscribe(subscription: Subscription) -> dict:
        if not store.allowed(subscription.endpoint):
            raise HTTPException(422, "unknown push service")
        try:
            store.add(subscription)
        except TooManySubscriptions as exc:
            raise HTTPException(409, "too many phones are subscribed") from exc
        except OSError as exc:
            log.error("could not store a push subscription: %s", exc.strerror)
            raise HTTPException(503, "could not store the subscription") from exc
        return {"ok": True}

    @app.post("/api/push/unsubscribe", status_code=204)
    async def unsubscribe(target: Endpoint) -> None:
        try:
            store.remove(target.endpoint)
        except OSError as exc:
            log.error("could not remove a push subscription: %s", exc.strerror)
            raise HTTPException(503, "could not remove the subscription") from exc
