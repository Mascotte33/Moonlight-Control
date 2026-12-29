from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FULL_STAMINA_MINUTES = 2520
XP_PER_TICK = 5


def experience_for(level: int) -> int:
    return 50 * (level**3 - 6 * level**2 + 17 * level - 12) // 3


@dataclass
class FakeCharacter:
    level: int = 100
    experience: int = experience_for(100)
    account: int = 0

    def hunt(self) -> None:
        self.experience += XP_PER_TICK
        while self.experience >= experience_for(self.level + 1):
            self.level += 1

    def read(self, uptime_s: float) -> dict[str, Any]:
        return {
            "level": self.level,
            "stamina_minutes": max(0, FULL_STAMINA_MINUTES - int(uptime_s // 60)),
            "experience": self.experience,
            "account": self.account,
        }

    def unread(self) -> dict[str, Any]:
        return dict.fromkeys(self.read(0))
