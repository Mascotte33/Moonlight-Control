from __future__ import annotations

import logging
from collections.abc import Callable

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

log = logging.getLogger("mlc.agent.state_ws")

SLOW_CLIENT = 1013


def state_ws_router(
    read_payload: Callable[[], dict],
    interval_s: float = 0.1,
    send_timeout_s: float = 5.0,
) -> APIRouter:
    router = APIRouter()

    async def wait_disconnect(socket: WebSocket) -> None:
        while (await socket.receive())["type"] != "websocket.disconnect":
            pass

    async def drop_slow(socket: WebSocket) -> None:
        log.warning("state stream: client too slow, closing")
        with anyio.move_on_after(1.0, shield=True):
            try:
                await socket.close(SLOW_CLIENT)
            except (WebSocketDisconnect, OSError, RuntimeError):
                pass

    async def push(socket: WebSocket) -> None:
        last: dict | None = None
        while True:
            payload = await anyio.to_thread.run_sync(read_payload)
            if payload != last:
                with anyio.move_on_after(send_timeout_s) as scope:
                    await socket.send_json(payload)
                if scope.cancelled_caught:
                    await drop_slow(socket)
                    return
                last = payload
            await anyio.sleep(interval_s)

    @router.websocket("/ws/state")
    async def state_stream(socket: WebSocket) -> None:
        await socket.accept()
        async with anyio.create_task_group() as group:

            async def watch() -> None:
                await wait_disconnect(socket)
                group.cancel_scope.cancel()

            group.start_soon(watch)
            try:
                await push(socket)
            except (WebSocketDisconnect, OSError):
                pass
            group.cancel_scope.cancel()

    return router
