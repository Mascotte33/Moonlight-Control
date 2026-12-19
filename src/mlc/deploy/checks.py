from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from mlc.deploy.hosts import Host

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ProbeError(Exception):
    pass


def _get(host: Host, path: str, token: str | None, timeout: float) -> dict:
    request = urllib.request.Request(f"http://{host.address}:{host.port}{path}")  # noqa: S310 - http URL built from the inventory
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with _OPENER.open(request, timeout=timeout) as reply:
            body = json.loads(reply.read())
    except urllib.error.HTTPError as exc:
        raise ProbeError(f"GET {path} answered {exc.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ProbeError(f"GET {path} failed: {exc}") from None
    if not isinstance(body, dict):
        raise ProbeError(f"GET {path} did not answer a JSON object")
    return body


def reported_live_mode(host: Host, token: str, timeout: float = 3.0) -> bool | None:
    try:
        body = _get(host, "/state", token, timeout)
    except ProbeError:
        return None
    snapshot = body.get("snapshot")
    bot = snapshot.get("bot") if isinstance(snapshot, dict) else None
    live = bot.get("live_mode") if isinstance(bot, dict) else None
    return live if isinstance(live, bool) else None


def failed_check(
    host: Host, token: str, timeout: float = 3.0, bot_optional: bool = False
) -> str | None:
    try:
        health = _get(host, "/health", None, timeout)
    except ProbeError as exc:
        return f"health: {exc}"
    if health.get("agent") != "ok":
        return f"health: agent is {health.get('agent')!r}"
    try:
        state = _get(host, "/state", token, timeout)
    except ProbeError as exc:
        return f"state: {exc}"
    if bot_optional and state.get("status") == "no_bot":
        return None
    if state.get("status") != "ok":
        return f"state: status is {state.get('status')!r}, not fresh"
    snapshot = state.get("snapshot")
    bot = snapshot.get("bot") if isinstance(snapshot, dict) else None
    live = bot.get("live_mode") if isinstance(bot, dict) else None
    if live is not False:
        return f"state: live_mode is {live!r}, not false"
    return None


def wait_until_checked(
    host: Host, token: str, timeout: float, interval: float = 1.0, bot_optional: bool = False
) -> str | None:
    deadline = time.monotonic() + timeout
    while True:
        failure = failed_check(
            host, token, max(0.2, min(3.0, deadline - time.monotonic())), bot_optional
        )
        if failure is None or time.monotonic() + interval > deadline:
            return failure
        time.sleep(interval)
