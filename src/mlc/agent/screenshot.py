from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

Capture = Callable[[], bytes]

CAPTURE_TIMEOUT_S = 10.0

log = logging.getLogger(__name__)


class ScreenshotUnavailable(Exception):
    pass


def display_problem(environ: Mapping[str, str]) -> str | None:
    if environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or environ.get("WAYLAND_DISPLAY"):
        return "wayland session not supported, X11 only"
    if not environ.get("DISPLAY"):
        return "no display (DISPLAY is not set)"
    return None


def capture_screen() -> bytes:
    problem = display_problem(os.environ)
    if problem:
        raise ScreenshotUnavailable(problem)
    import mss
    import mss.tools

    with mss.MSS() as screen:
        shot = screen.grab(screen.monitors[0])
        png = mss.tools.to_png(shot.rgb, shot.size)
    if not png:
        raise ScreenshotUnavailable("capture returned no image")
    return png


def start_capture(capture: Capture) -> Future[bytes]:
    future: Future[bytes] = Future()
    future.set_running_or_notify_cancel()

    def run() -> None:
        try:
            future.set_result(capture())
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, name="mlc-screenshot", daemon=True).start()
    return future


def screenshot_router(
    capture: Capture = capture_screen, timeout_s: float = CAPTURE_TIMEOUT_S
) -> APIRouter:
    router = APIRouter()
    in_flight: list[Future[bytes]] = []

    @router.get("/screenshot")
    async def screenshot() -> Response:
        if in_flight and not in_flight[0].done():
            raise HTTPException(status_code=503, detail="capture busy")
        future = start_capture(capture)
        in_flight[:] = [future]
        try:
            png = await asyncio.wait_for(asyncio.wrap_future(future), timeout_s)
        except TimeoutError as exc:
            log.warning("screenshot capture timed out after %.1f s", timeout_s)
            raise HTTPException(status_code=503, detail="capture timed out") from exc
        except ScreenshotUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            log.warning("screenshot capture failed: %r", exc)
            raise HTTPException(
                status_code=503, detail=f"capture failed: {type(exc).__name__}"
            ) from exc
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})

    return router
