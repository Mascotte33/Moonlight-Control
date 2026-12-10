from __future__ import annotations

import logging
import queue
import re
import threading
from collections.abc import Callable

from mlc.agent.alert_sender import Sender
from mlc.agent.alerts import AlertTracker

log = logging.getLogger("mlc.agent.alerts")

QUEUE_MAX = 20


def _char_pattern(char: str) -> str:
    encoded = "".join(f"%(?i:{byte:02x})" for byte in char.encode())
    forms = [re.escape(char), encoded] + (["\\+"] if char == " " else [])
    return "(?:" + "|".join(forms) + ")"


def _secret_pattern(secret: str) -> re.Pattern[str]:
    return re.compile("".join(_char_pattern(char) for char in secret))


class AlertDispatcher:
    def __init__(self, sender: Sender, secret: str = "", maxsize: int = QUEUE_MAX) -> None:
        self._sender = sender
        self._pattern = _secret_pattern(secret) if secret else None
        self._queue: queue.Queue[str | None] = queue.Queue(maxsize=maxsize)
        self._thread = threading.Thread(target=self._run, name="mlc-alert-sender", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout_s: float = 1.0) -> None:
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout_s)

    def submit(self, text: str) -> bool:
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            log.warning("alert dropped: send queue full")
            return False
        return True

    def _redact(self, text: str) -> str:
        return self._pattern.sub("***", text) if self._pattern else text

    def _run(self) -> None:
        while (text := self._queue.get()) is not None:
            try:
                self._sender(text)
            except Exception as exc:  # noqa: BLE001 - any send failure must only be logged, never stop the agent
                log.warning("alert send failed: %s: %s", type(exc).__name__, self._redact(str(exc)))
            else:
                log.info("alert sent: %s", text)


class AlertWatcher:
    def __init__(
        self,
        read_state: Callable[[], tuple[dict | None, str]],
        dispatcher: AlertDispatcher,
        tracker: AlertTracker | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self._read_state = read_state
        self._dispatcher = dispatcher
        self._tracker = tracker or AlertTracker()
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="mlc-alert-watcher", daemon=True)

    def start(self) -> None:
        self._dispatcher.start()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(self._interval_s + 1.0)
        self._dispatcher.stop()

    def check(self) -> None:
        message = self._tracker.observe(*self._read_state())
        if message:
            self._dispatcher.submit(message)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as exc:  # noqa: BLE001 - the watcher must survive any bad read and keep polling
                log.warning("alert check failed: %s", type(exc).__name__)
            self._stop.wait(self._interval_s)
