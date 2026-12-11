"""Emulator of the Moonlight Leonardo firmware's serial protocol.

Mirrors firmware/moonlight/moonlight.ino in the Moonlight repo:
  K/D/U <combo>, M <dx> <dy>, A <x> <y>, C/H/R L|R, P -> PONG, X -> release all.
  Every line gets exactly one reply: OK, PONG or ERR.
  Watchdog: no line for 10 s releases every input.
  Kill switch: when engaged, releases every input immediately.

Used in CI so safety behaviour (release-all on stop, watchdog) is tested without hardware.
Run as a process with `mlc-fake-arduino`; it prints the pty path to connect to.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_MOUSE_DELTA = 4000
ABS_MOUSE_MAX = 32767
WATCHDOG_S = 10.0

MODIFIERS = {"ctrl", "alt", "shift", "meta", "win", "cmd"}
NAMED_KEYS = {
    "tab",
    "enter",
    "return",
    "space",
    "backspace",
    "back",
    "delete",
    "del",
    "insert",
    "ins",
    "home",
    "end",
    "pgup",
    "pgdn",
    "pgdown",
    "up",
    "down",
    "left",
    "right",
    "esc",
    "escape",
}


def _valid_key(token: str) -> bool:
    t = token.lower()
    if t in MODIFIERS or t in NAMED_KEYS:
        return True
    if len(t) == 1 and (t.isalpha() or t.isdigit()):
        return True
    return t.startswith("f") and t[1:].isdigit() and 1 <= int(t[1:]) <= 24


def _parse_combo(tokens: list[str]) -> list[str] | None:
    keys = [k.lower() for tok in tokens for k in tok.split("+") if k]
    if not keys or not all(_valid_key(k) for k in keys):
        return None
    return keys


def _strict_int(s: str) -> int | None:
    body = s[1:] if s[:1] in "+-" else s
    return int(s) if body.isdigit() else None


@dataclass
class FirmwareEmulator:
    clock: callable = time.monotonic
    held_keys: set[str] = field(default_factory=set)
    held_buttons: set[str] = field(default_factory=set)
    kill_switch: bool = False
    release_all_count: int = 0
    log: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.last_command = self.clock()

    @property
    def anything_held(self) -> bool:
        return bool(self.held_keys or self.held_buttons)

    def release_all(self) -> None:
        self.held_keys.clear()
        self.held_buttons.clear()
        self.release_all_count += 1

    def tick(self) -> None:
        """Call regularly; applies the kill switch and the watchdog."""
        if self.kill_switch and self.anything_held:
            self.release_all()
        if self.clock() - self.last_command >= WATCHDOG_S and self.anything_held:
            self.release_all()

    def process_line(self, line: str) -> str:
        self.last_command = self.clock()
        self.log.append(line)
        reply = self._dispatch(line.split())
        self.tick()
        return reply

    def _dispatch(self, tok: list[str]) -> str:
        if not tok or len(tok[0]) != 1:
            return "ERR"
        cmd, args = tok[0], tok[1:]
        if cmd in "KDU":
            keys = _parse_combo(args)
            if keys is None:
                return "ERR"
            if cmd == "D":
                self.held_keys.update(keys)
            elif cmd == "U":
                self.held_keys.difference_update(keys)
            return "OK"
        if cmd in "MA" and len(args) == 2:
            a, b = _strict_int(args[0]), _strict_int(args[1])
            if a is None or b is None:
                return "ERR"
            if cmd == "M" and max(abs(a), abs(b)) <= MAX_MOUSE_DELTA:
                return "OK"
            if cmd == "A" and 0 <= a <= ABS_MOUSE_MAX and 0 <= b <= ABS_MOUSE_MAX:
                return "OK"
            return "ERR"
        if cmd in "CHR" and len(args) == 1 and args[0] in ("L", "R"):
            if cmd == "H":
                self.held_buttons.add(args[0])
            elif cmd == "R":
                self.held_buttons.discard(args[0])
            return "OK"
        if cmd == "P" and not args:
            return "PONG"
        if cmd == "X" and not args:
            self.release_all()
            return "OK"
        return "ERR"


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - thin process wrapper
    import argparse
    import pty
    import select

    from mlc.sim.leonardo_bootloader import BootloaderTouch

    parser = argparse.ArgumentParser(description="Emulate the Moonlight firmware on a pty.")
    parser.add_argument("--log", type=Path, default=None, help="append every line and its reply")
    parser.add_argument(
        "--bootloader",
        type=Path,
        default=None,
        help="path where a 1200-baud touch makes the bootloader port appear for 8 s",
    )
    args = parser.parse_args(argv)
    master, slave = pty.openpty()
    print(os.ttyname(slave), flush=True)
    emu = FirmwareEmulator()
    touch = None
    if args.bootloader:
        touch = BootloaderTouch(master, args.bootloader, os.ttyname(slave), emu.release_all)
    buf = b""
    while True:
        ready, _, _ = select.select([master], [], [], 0.05)
        emu.tick()
        if touch:
            touch.poll()
        if not ready:
            continue
        buf += os.read(master, 1024)
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            reply = emu.process_line(raw.decode(errors="replace").strip("\r"))
            os.write(master, (reply + "\r\n").encode())
            if args.log:
                with args.log.open("a") as log:
                    log.write(f"{raw.decode(errors='replace').strip()} -> {reply}\n")


if __name__ == "__main__":  # pragma: no cover
    main()
