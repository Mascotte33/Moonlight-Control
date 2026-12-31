from __future__ import annotations

import os
import stat
import time
from pathlib import Path

CHECK = "arduino_port_free"
IN_USE = "port in use"
UNKNOWN = "cannot tell whether the port is in use"
PROC = Path("/proc")
SYS_TTY = Path("/sys/class/tty")
# The kernel drops the driver reference of a closed tty from a work queue, a moment after close().
RELEASE_WAIT_S = 2.0


def _usage(reason: str | None, detail: str, use_count: int | None = None) -> dict:
    text = f"{reason}: {detail}" if reason else detail
    return {
        "check": CHECK,
        "ok": reason is None,
        "detail": text,
        "reason": reason,
        "use_count": use_count,
    }


def is_pty(port: str) -> bool:
    return os.path.realpath(port).startswith("/dev/pts/")


def visible_holders(rdev: int, proc: Path = PROC) -> list[str]:
    holders = []
    for fd in proc.glob("[0-9]*/fd/*"):
        if fd.parents[1].name == str(os.getpid()):
            continue
        try:
            if not os.readlink(fd).startswith("/dev/"):
                continue
            found = fd.stat()
            if stat.S_ISCHR(found.st_mode) and found.st_rdev == rdev:
                name = (fd.parents[1] / "comm").read_text().strip()
                holders.append(f"{name} (pid {fd.parents[1].name})")
        except OSError:
            continue
    return sorted(set(holders))


def driver_use_count(port: str, sys_tty: Path = SYS_TTY) -> int | None:
    # The kernel holds a reference on the tty driver's module while any process has a port open.
    name = os.path.basename(os.path.realpath(port))
    try:
        count = int((sys_tty / name / "device" / "driver" / "module" / "refcnt").read_text())
    except (OSError, ValueError):
        return None
    return count if count >= 0 else None


def port_free(port: str, proc: Path = PROC, sys_tty: Path = SYS_TTY) -> dict:
    try:
        holders = visible_holders(os.stat(port).st_rdev, proc)
    except OSError as exc:
        return _usage(UNKNOWN, str(exc))
    if holders:
        return _usage(IN_USE, f"{port} is open in {', '.join(holders)}")
    count = driver_use_count(port, sys_tty)
    if count is None:
        return _usage(UNKNOWN, f"no readable use count for the driver of {port}")
    if count:
        return _usage(IN_USE, f"the driver of {port} has a port open in a process not visible here")
    return _usage(None, f"no process has {port} open")


def own_open_counted(port: str, sys_tty: Path = SYS_TTY) -> dict:
    count = driver_use_count(port, sys_tty)
    if count:
        return _usage(None, f"our own open of {port} is counted", count)
    return _usage(UNKNOWN, f"the driver use count of {port} did not change when it was opened")


def own_open_released(port: str, sys_tty: Path = SYS_TTY, wait_s: float = RELEASE_WAIT_S) -> dict:
    deadline = time.monotonic() + wait_s
    while count := driver_use_count(port, sys_tty):
        if time.monotonic() >= deadline:
            return _usage(IN_USE, f"the driver of {port} still has a port open after our own close")
        time.sleep(0.02)
    if count is None:
        return _usage(
            UNKNOWN, f"no readable use count for the driver of {port} after our own close"
        )
    return _usage(None, f"no process has {port} open after our own close")


def only_own_open(port: str, own_count: int, proc: Path = PROC, sys_tty: Path = SYS_TTY) -> dict:
    try:
        holders = visible_holders(os.stat(port).st_rdev, proc)
    except OSError as exc:
        return _usage(UNKNOWN, str(exc))
    if holders:
        return _usage(IN_USE, f"{port} was also opened in {', '.join(holders)}")
    count = driver_use_count(port, sys_tty)
    if count is None or count < own_count:
        return _usage(
            UNKNOWN, f"use count of {port} is {count}, our own open alone gave {own_count}"
        )
    if count > own_count:
        return _usage(IN_USE, f"{port} was also opened in a process not visible here", count)
    return _usage(None, f"no other process has {port} open", count)
