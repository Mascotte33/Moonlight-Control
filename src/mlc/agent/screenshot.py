from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

Capture = Callable[[], bytes]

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


def screenshot_router(capture: Capture = capture_screen) -> APIRouter:
    router = APIRouter()

    @router.get("/screenshot")
    def screenshot() -> Response:
        try:
            png = capture()
        except ScreenshotUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - any capture failure must become a 503, never kill the agent
            log.warning("screenshot capture failed: %r", exc)
            raise HTTPException(
                status_code=503, detail=f"capture failed: {type(exc).__name__}"
            ) from exc
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})

    return router
