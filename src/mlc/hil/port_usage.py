from __future__ import annotations

import os
import stat
from pathlib import Path

CHECK = "arduino_port_free"
IN_USE = "port in use"
UNKNOWN = "cannot tell whether the port is in use"
PROC = Path("/proc")
SYS_TTY = Path("/sys/class/tty")


def _usage(reason: str | None, detail: str) -> dict:
    text = f"{reason}: {detail}" if reason else detail
    return {"check": CHECK, "ok": reason is None, "detail": text, "reason": reason}


def is_pty(port: str) -> bool:
    return os.path.realpath(port).startswith("/dev/pts/")


def visible_holders(rdev: int, proc: Path = PROC) -> list[str]:
    holders = []
    for fd in proc.glob("[0-9]*/fd/*"):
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
    if driver_use_count(port, sys_tty):
        return _usage(None, f"no other process had {port} open")
    return _usage(UNKNOWN, f"the driver use count of {port} did not change when it was opened")
