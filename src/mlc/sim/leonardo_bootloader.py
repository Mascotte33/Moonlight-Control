"""Emulates the Leonardo's 1200-baud touch on a pty master.

Setting the port to 1200 baud resets a real Leonardo into its Caterina bootloader, which shows up
as a new serial port for about 8 s. Here that port is a symlink that exists for the same window.
"""

from __future__ import annotations

import termios
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TOUCH_BAUD = termios.B1200
SAFE_BAUD = termios.B115200
BOOTLOADER_S = 8.0


@dataclass
class BootloaderTouch:
    master: int
    path: Path
    target: str
    on_reset: Callable[[], None] = lambda: None
    clock: Callable[[], float] = time.monotonic
    window_s: float = BOOTLOADER_S
    touches: int = 0
    _until: float | None = field(default=None, init=False)

    def poll(self) -> None:
        attrs = termios.tcgetattr(self.master)
        if attrs[5] == TOUCH_BAUD:
            attrs[4] = attrs[5] = SAFE_BAUD
            termios.tcsetattr(self.master, termios.TCSANOW, attrs)
            self.touches += 1
            self.on_reset()
            self.path.unlink(missing_ok=True)
            self.path.symlink_to(self.target)
            self._until = self.clock() + self.window_s
        if self._until is not None and self.clock() >= self._until:
            self.path.unlink(missing_ok=True)
            self._until = None
