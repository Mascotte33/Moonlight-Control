from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from mlc.observability.fake_stack import FakeStack

Step = Callable[[FakeStack], None]


@dataclass(frozen=True)
class Fault:
    name: str
    alert: str
    inject: Step
    clear: Step
    releases: bool


FAULTS = (
    Fault(
        "bot-stopped",
        "MlcBotStopped",
        lambda s: s.command("stop"),
        lambda s: s.command("resume"),
        releases=True,
    ),
    Fault(
        "bot-error",
        "MlcBotError",
        lambda s: s.set_fault("error"),
        FakeStack.clear_fault,
        releases=True,
    ),
    Fault(
        "bot-stale",
        "MlcBotStale",
        FakeStack.freeze_bot,
        FakeStack.thaw_bot,
        releases=False,
    ),
    Fault(
        "safety-trip",
        "MlcSafetyTripped",
        lambda s: s.set_fault("black_frame"),
        FakeStack.clear_fault,
        releases=True,
    ),
    Fault(
        "agent-killed",
        "MlcAgentDown",
        FakeStack.kill_agent,
        FakeStack.start_agent,
        releases=False,
    ),
)
