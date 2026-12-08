from __future__ import annotations

import time
from collections.abc import Callable

ALERT_STATUSES = ("stale", "no_bot", "invalid", "unreadable")
ALERT_BOT_STATES = ("error", "stopped")
COOLDOWN_S = 60.0


def conditions(
    snap: dict | None, status: str, previous: frozenset[str] = frozenset()
) -> frozenset[str]:
    found = {f"status:{status}"} if status in ALERT_STATUSES else set()
    if snap is None:
        found |= {c for c in previous if not c.startswith("status:")}
        return frozenset(found)
    if snap["bot"]["state"] in ALERT_BOT_STATES:
        found.add(f"bot:{snap['bot']['state']}")
    found |= {f"safety:{name}" for name in snap["safety"]["tripped"]}
    return frozenset(found)


def describe(condition: str) -> str:
    kind, value = condition.split(":", 1)
    return {
        "status": f"agent status {value}",
        "bot": f"bot state {value}",
        "safety": f"safety tripped {value}",
    }[kind]


class AlertTracker:
    def __init__(
        self, cooldown_s: float = COOLDOWN_S, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.active: frozenset[str] = frozenset()
        self.last_sent: dict[str, float] = {}
        self.cooldown_s = cooldown_s
        self.clock = clock

    def observe(self, snap: dict | None, status: str) -> str | None:
        current = conditions(snap, status, self.active)
        new = sorted(current - self.active)
        self.active = current
        now = self.clock()
        due = [
            c for c in new if now - self.last_sent.get(c, -self.cooldown_s - 1) > self.cooldown_s
        ]
        if not due:
            return None
        for c in due:
            self.last_sent[c] = now
        return "Moonlight needs attention: " + ", ".join(describe(c) for c in due)
