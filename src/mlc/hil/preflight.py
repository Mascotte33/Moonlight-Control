from __future__ import annotations

import json
import os
import stat
import subprocess
import urllib.request
from collections.abc import Callable
from pathlib import Path

Runner = Callable[[list[str]], str]
Fetch = Callable[[str], dict]


def run_command(argv: list[str]) -> str:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False)  # noqa: S603 - fixed argv
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"error: {exc}"
    return result.stdout


def fetch_json(url: str) -> dict:
    token = os.environ.get("MLC_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - URL is the local agent
    with urllib.request.urlopen(request, timeout=5) as resp:  # noqa: S310 - URL is the local agent, checked by caller
        return json.loads(resp.read())


def check(name: str, ok: bool, detail: str) -> dict:
    return {"check": name, "ok": ok, "detail": detail}


def port_present(port: str) -> dict:
    path = Path(port)
    if not path.exists():
        return check(
            "arduino_port", False, f"{port} missing: Arduino unplugged or udev rule not applied"
        )
    if not stat.S_ISCHR(path.stat().st_mode):
        return check("arduino_port", False, f"{port} is not a character device")
    return check("arduino_port", True, f"{port} -> {path.resolve()}")


def modemmanager_off(run: Runner = run_command) -> dict:
    out = run(["systemctl", "is-active", "ModemManager"]).strip()
    if out == "active":
        return check("modemmanager_off", False, "ModemManager is active and can grab the Leonardo")
    return check("modemmanager_off", True, f"ModemManager: {out or 'not installed'}")


def _sessions(run: Runner) -> list[dict]:
    sessions = []
    for line in run(["loginctl", "list-sessions", "--no-legend"]).splitlines():
        fields = line.split()
        if not fields or fields[0].startswith("error:"):
            continue
        props = run(["loginctl", "show-session", fields[0], "-p", "Type", "-p", "LockedHint"])
        sessions.append(dict(p.split("=", 1) for p in props.splitlines() if "=" in p))
    return sessions


def screen_unlocked(run: Runner = run_command) -> dict:
    graphical = [s for s in _sessions(run) if s.get("Type") == "x11"]
    if not graphical:
        return check("screen_unlocked", False, "no X11 session: the bot would be blind")
    if any(s.get("LockedHint") == "yes" for s in graphical):
        return check("screen_unlocked", False, "X11 session is locked: the bot would be blind")
    return check("screen_unlocked", True, f"{len(graphical)} unlocked X11 session(s)")


def live_mode_off(agent_url: str, fetch: Fetch = fetch_json, env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    if env.get("MLC_LIVE_MODE") != "false":
        return check(
            "live_mode_off",
            False,
            f"MLC_LIVE_MODE must be 'false', got {env.get('MLC_LIVE_MODE')!r}",
        )
    try:
        state = fetch(f"{agent_url}/state")
    except Exception as exc:  # noqa: BLE001 - an unreachable agent is a failed check, not a crash
        return check("live_mode_off", False, f"agent unreachable at {agent_url}: {exc}")
    snapshot = state.get("snapshot") or {}
    live = (snapshot.get("bot") or {}).get("live_mode")
    if live is True:
        return check("live_mode_off", False, "bot reports live_mode true")
    return check(
        "live_mode_off", True, f"agent status {state.get('status')!r}, bot live_mode {live!r}"
    )
