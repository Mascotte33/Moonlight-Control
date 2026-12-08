from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future

MAX_HUNG_READS = 4
RETRY_AFTER_TIMEOUTS = 20
MAX_RETRY_S = 300.0

log = logging.getLogger(__name__)


def start_daemon[T](call: Callable[[], T], name: str) -> Future[T]:
    future: Future[T] = Future()
    future.set_running_or_notify_cancel()

    def run() -> None:
        try:
            future.set_result(call())
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, name=name, daemon=True).start()
    return future


class BoundedRead[T]:
    def __init__(self, read: Callable[[], T], timeout_s: float, on_timeout: T) -> None:
        self._read = read
        self._timeout_s = timeout_s
        self._on_timeout = on_timeout
        self._lock = threading.Lock()
        self._hung: list[Future[T]] = []
        self._latest: tuple[Future[T], float] | None = None

    def __call__(self) -> T:
        with self._lock:
            future = self._current()
        try:
            return future.result(self._timeout_s)
        except TimeoutError:
            log.warning("read did not finish within %.1f s", self._timeout_s)
            return self._on_timeout

    def _current(self) -> Future[T]:
        self._hung = [f for f in self._hung if not f.done()]
        now = time.monotonic()
        if self._latest is not None:
            latest, started = self._latest
            if not latest.done() and now - started < self._wait_before_new_read():
                return latest
        future = start_daemon(self._read, "mlc-bounded-read")
        self._hung.append(future)
        self._latest = (future, now)
        return future

    def _wait_before_new_read(self) -> float:
        over = len(self._hung) - MAX_HUNG_READS
        if over < 0:
            return self._timeout_s
        return min(self._timeout_s * RETRY_AFTER_TIMEOUTS * 2**over, MAX_RETRY_S)
