from __future__ import annotations

import os
import select
import termios
import time
import tty
from pathlib import Path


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

    def exchange(self, line: str) -> str:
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
