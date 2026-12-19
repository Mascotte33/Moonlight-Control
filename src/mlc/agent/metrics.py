from __future__ import annotations

import time
from collections.abc import Callable

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
STATUSES = ("ok", "stale", "no_bot", "invalid", "unreadable")
BOT_STATES = ("starting", "running", "paused", "stopping", "stopped", "error")
FAMILIES = (
    ("mlc_bot_status", "1 for the agent's current view of the bot, 0 for the other statuses."),
    ("mlc_bot_state", "1 for the state the bot reports, 0 for the other states."),
    ("mlc_safety_tripped", "1 per safety rule the bot reports as tripped."),
    ("mlc_live_mode", "1 when the bot sends input to the game, 0 otherwise."),
    ("mlc_state_age_seconds", "Seconds since the bot took the last state snapshot."),
)

StateRead = Callable[[], tuple[dict | None, str]]


def escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def sample(name: str, value: float, label: tuple[str, str] | None = None) -> str:
    labels = f'{{{label[0]}="{escape_label(label[1])}"}}' if label else ""
    return f"{name}{labels} {value}"


def samples(snap: dict | None, status: str, now: float) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {name: [] for name, _ in FAMILIES}
    out["mlc_bot_status"] = [
        sample("mlc_bot_status", int(s == status), ("status", s)) for s in STATUSES
    ]
    if snap is None:
        return out
    bot = snap["bot"]
    out["mlc_bot_state"] = [
        sample("mlc_bot_state", int(s == bot["state"]), ("state", s)) for s in BOT_STATES
    ]
    out["mlc_safety_tripped"] = [
        sample("mlc_safety_tripped", 1, ("name", rule)) for rule in snap["safety"]["tripped"]
    ]
    out["mlc_live_mode"] = [sample("mlc_live_mode", int(bot["live_mode"] is True))]
    out["mlc_state_age_seconds"] = [
        sample("mlc_state_age_seconds", float(max(0.0, now - snap["ts"])))
    ]
    return out


def render(snap: dict | None, status: str, now: float) -> str:
    rows = samples(snap, status, now)
    lines: list[str] = []
    for name, help_text in FAMILIES:
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge", *rows[name]]
    return "\n".join(lines) + "\n"


def metrics_router(read_state: StateRead) -> APIRouter:
    router = APIRouter()

    @router.get("/metrics")
    def metrics() -> PlainTextResponse:
        snap, status = read_state()
        return PlainTextResponse(render(snap, status, time.time()), media_type=CONTENT_TYPE)

    return router
