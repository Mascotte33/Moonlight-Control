from __future__ import annotations

import os
import select
import termios
import time
import tty
from pathlib import Path

# The Leonardo's USB CDC can deliver a reply queued before open a few ms after the port opens.
SETTLE_S = 0.2
DRAIN_MAX_S = 1.0


class SerialTimeoutError(RuntimeError):
    pass


class SerialLine:
    def __init__(self, path: str | Path, timeout_s: float = 2.0) -> None:
        self.path = str(path)
        self.timeout_s = timeout_s
        self.fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.fd)
        attrs = termios.tcgetattr(self.fd)
        attrs[3] &= ~termios.ECHO
        # The Leonardo enters its bootloader when the port is opened at 1200 baud; 115200 is safe.
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self.settled = False

    def discard_stale(self) -> bytes:
        quiet_s = 0.0 if self.settled else SETTLE_S
        self.settled = True
        deadline = time.monotonic() + DRAIN_MAX_S
        dropped = b""
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.fd], [], [], quiet_s)
            if not ready:
                break
            chunk = os.read(self.fd, 1024)
            if not chunk:
                break
            dropped += chunk
        return dropped

    def exchange(self, line: str) -> str:
        self.discard_stale()
        os.write(self.fd, (line + "\n").encode())
        deadline = time.monotonic() + self.timeout_s
        buf = b""
        while not buf.endswith(b"\n"):
            left = deadline - time.monotonic()
            if left <= 0:
                raise SerialTimeoutError(
                    f"no reply to {line!r} within {self.timeout_s}s on {self.path}"
                )
            ready, _, _ = select.select([self.fd], [], [], left)
            if ready:
                buf += os.read(self.fd, 1)
        return buf.decode(errors="replace").strip()

    def close(self) -> None:
        os.close(self.fd)

    def __enter__(self) -> SerialLine:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
