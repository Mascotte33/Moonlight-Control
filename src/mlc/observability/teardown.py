from __future__ import annotations

import signal
from collections.abc import Callable, Iterator
from contextlib import contextmanager


@contextmanager
def signals_ignored() -> Iterator[None]:
    previous = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def run_all(steps: list[Callable[[], object]]) -> list[str]:
    problems = []
    for step in steps:
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - every later teardown step must still run
            problems.append(str(exc))
    return problems
