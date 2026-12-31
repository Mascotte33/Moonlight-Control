from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable

import httpx

from mlc.hub.poll_errors import PollErrorLog
from mlc.hub.targets import Worker

DEFAULT_TIMEOUT_S = 2.0
MAX_TIMEOUT_S = 30.0


def agent_timeout(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise ValueError(f"MLC_HUB_AGENT_TIMEOUT={value!r} is not a number") from exc
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_TIMEOUT_S:
        raise ValueError(
            f"MLC_HUB_AGENT_TIMEOUT={value!r} must be above 0 and at most {MAX_TIMEOUT_S:g} s"
        )
    return seconds


class InvalidReply(ValueError):
    pass


def text(value: object, field: str) -> str | None:
    if value is None or (isinstance(value, str) and value.isprintable()):
        return value
    raise InvalidReply(f"agent reply has an invalid {field}")


def flag(value: object, field: str) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raise InvalidReply(f"agent reply has an invalid {field}")


def age_s(ts: object, now: float) -> float | None:
    if isinstance(ts, bool) or not isinstance(ts, int | float):
        return None
    try:
        age = round(now - ts, 3)
    except OverflowError as exc:
        raise InvalidReply("agent reply has an invalid ts") from exc
    if not math.isfinite(age):
        raise InvalidReply("agent reply has an invalid ts")
    return age


def reading(health: object, state: object, now: float) -> dict:
    if not isinstance(health, dict) or not isinstance(state, dict):
        raise InvalidReply("agent reply is not a JSON object")
    snapshot = state.get("snapshot")
    bot = snapshot.get("bot") if isinstance(snapshot, dict) else None
    bot = bot if isinstance(bot, dict) else {}
    ts = snapshot.get("ts") if isinstance(snapshot, dict) else None
    return {
        "health": {key: text(health.get(key), f"health {key}") for key in ("agent", "bot")},
        "bot_status": text(state.get("status"), "bot status"),
        "bot_state": text(bot.get("state"), "bot state"),
        "live_mode": flag(bot.get("live_mode"), "live_mode"),
        "state_age_s": age_s(ts, now),
    }


EMPTY = {
    "health": None,
    "bot_status": None,
    "bot_state": None,
    "live_mode": None,
    "state_age_s": None,
}


class FleetPoller:
    def __init__(
        self,
        workers: list[Worker],
        agent_token: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.workers = workers
        self.timeout_s = timeout_s
        self.clock = clock
        self.auth = {"Authorization": f"Bearer {agent_token}"}
        self.last_ok: dict[str, float] = {}
        self.errors = PollErrorLog(agent_token)

    async def fetch(self, client: httpx.AsyncClient, worker: Worker, path: str) -> object:
        reply = await client.get(f"{worker.url}{path}", headers=self.auth)
        if reply.status_code != 200:
            raise InvalidReply(f"{path} answered {reply.status_code}")
        try:
            return reply.json()
        except ValueError as exc:
            raise InvalidReply(f"{path} is not JSON") from exc

    async def read(self, client: httpx.AsyncClient, worker: Worker) -> dict:
        health, state = await asyncio.gather(
            self.fetch(client, worker, "/health"), self.fetch(client, worker, "/state")
        )
        return reading(health, state, self.clock())

    def row(self, worker: Worker, status: str, error: str | None, data: dict) -> dict:
        seen = self.last_ok.get(worker.name)
        age = round(self.clock() - seen, 3) if seen is not None else None
        return {
            "name": worker.name,
            "url": worker.url,
            "status": status,
            "error": error,
            **data,
            "last_ok_age_s": age,
        }

    async def poll(self, client: httpx.AsyncClient, worker: Worker) -> dict:
        try:
            data = await asyncio.wait_for(self.read(client, worker), self.timeout_s)
        except (TimeoutError, httpx.TimeoutException):
            return self.row(worker, "stale", f"no answer within {self.timeout_s:g} s", EMPTY)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            return self.row(worker, "unreachable", type(exc).__name__, EMPTY)
        except InvalidReply as exc:
            return self.row(worker, "unreachable", str(exc), EMPTY)
        except Exception as exc:  # noqa: BLE001 - one bad agent must never hide the other workers
            self.errors.failed(worker.name, exc)
            return self.row(worker, "unreachable", type(exc).__name__, EMPTY)
        self.last_ok[worker.name] = self.clock()
        self.errors.recovered(worker.name)
        return self.row(worker, "ok", None, data)

    async def fleet(self) -> list[dict]:
        timeout = httpx.Timeout(self.timeout_s)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            return list(await asyncio.gather(*(self.poll(client, w) for w in self.workers)))
