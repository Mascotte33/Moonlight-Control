from __future__ import annotations

import time
import urllib.error
import urllib.request


def answers(url: str, timeout: float) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as reply:  # noqa: S310 - http URL built from the inventory
            return reply.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_for_health(url: str, timeout: float, interval: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if answers(url, max(0.1, min(interval, left))):
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(interval, left))
