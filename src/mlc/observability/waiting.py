from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from mlc.observability.errors import FaultSimError

POLL_S = 0.5


def wait_until(what: str, probe: Callable[[], Any], timeout_s: float) -> float:
    started = time.monotonic()
    last: object = None
    while True:
        try:
            last = probe()
            if last:
                return round(time.monotonic() - started, 1)
        except (OSError, ValueError) as exc:
            last = exc
        if time.monotonic() - started >= timeout_s:
            raise FaultSimError(f"{what} within {timeout_s:g} s (last: {last!r})")
        time.sleep(POLL_S)
