from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

from mlc.conformance.client import BotClient, CheckFailed, describe
from mlc.contract import ContractError, validate

MAX_CLOCK_AHEAD_S = 0.1


def _state_is(name: str) -> Callable[[dict[str, Any]], bool]:
    return lambda snap: snap["bot"]["state"] == name


def _ok(client: BotClient, cmd: str) -> dict[str, Any]:
    reply = client.command(cmd)
    if reply["ok"] is not True:
        raise CheckFailed(f"{cmd!r} replied ok:false ({reply.get('error')})")
    return reply


def _refused(client: BotClient, request: dict[str, Any], what: str) -> None:
    reply = client.send(request)
    if reply["ok"] is not False:
        raise CheckFailed(f"{what} was accepted with ok:true")
    if not reply.get("error"):
        raise CheckFailed(f"{what} got ok:false without an error message")


def _current(client: BotClient) -> dict[str, Any]:
    snap = _ok(client, "get_snapshot").get("snapshot")
    if snap is None:
        raise CheckFailed("get_snapshot reply has no snapshot")
    try:
        validate("state", client.check_live(snap))
    except ContractError as exc:
        raise CheckFailed(f"get_snapshot snapshot breaks state.v1 or state.v2: {exc}") from exc
    return client.check_time(snap, "get_snapshot")


def _kept_state(client: BotClient, before: str, what: str) -> None:
    after = _current(client)
    state = after["bot"]["state"]
    if state == before or (state == "paused" and after["safety"]["tripped"]):
        return
    raise CheckFailed(f"state changed from {before} after {what} ({describe(after)})")


def published_snapshot(client: BotClient) -> None:
    client.snapshot()


def state_file(client: BotClient) -> None:
    client.file_snapshot()


def heartbeat(client: BotClient) -> None:
    _ok(client, "heartbeat")


def get_snapshot(client: BotClient) -> None:
    _current(client)


def invalid_command(client: BotClient) -> None:
    before = _current(client)["bot"]["state"]
    _refused(client, {**client.request("pause"), "cmd": "dance"}, "unknown command 'dance'")
    _refused(client, {**client.request("pause"), "extra": 1}, "command with an unknown field")
    _kept_state(client, before, "an invalid command")


def wrong_schema_version(client: BotClient) -> None:
    before = _current(client)["bot"]["state"]
    _refused(client, client.request("pause", version=99), "pause with schema_version 99")
    _kept_state(client, before, "a wrong-version command")


def pause(client: BotClient) -> None:
    _ok(client, "pause")
    client.wait_for(_state_is("paused"), "state=paused")


def _running_or_tripped(snap: dict[str, Any]) -> bool:
    state = snap["bot"]["state"]
    return state == "running" or (state == "paused" and bool(snap["safety"]["tripped"]))


def resume(client: BotClient) -> None:
    reply = client.command("resume")
    if reply["ok"]:
        seen = client.wait_for(_running_or_tripped, "state=running")
        if seen["bot"]["state"] == "running":
            return
        reply = client.command("resume")
        if reply["ok"]:
            client.wait_for(_state_is("running"), "state=running")
            return
    if not reply.get("error"):
        raise CheckFailed("resume refused without an error message")
    if not _current(client)["safety"]["tripped"]:
        raise CheckFailed(f"resume refused ({reply['error']}) but no safety rule is tripped")


def dead_man(pc_silent_after_s: float) -> Callable[[BotClient], None]:
    def check(client: BotClient) -> None:
        sent_at = time.time()
        _ok(client, "heartbeat")
        armed = False

        def fired(snap: dict[str, Any]) -> bool:
            nonlocal armed
            if snap["ts"] < sent_at:
                return False
            if "pc_silent" not in snap["safety"]["tripped"]:
                armed = True
                return False
            return armed and snap["bot"]["state"] == "paused"

        seen = client.wait_for(
            fired, "pc_silent and state=paused", pc_silent_after_s + client.timeout_s
        )
        if client.clock_ahead_s > MAX_CLOCK_AHEAD_S:
            raise CheckFailed(
                f"snapshot ts was {client.clock_ahead_s:.2f} s in the future, "
                "silence not measurable"
            )
        waited = seen["ts"] - sent_at
        if waited < pc_silent_after_s * 0.5:
            raise CheckFailed(f"pc_silent after {waited:.2f} s, before {pc_silent_after_s:g} s")
        _ok(client, "heartbeat")

    return check


def stop(client: BotClient) -> None:
    _ok(client, "stop")
    client.wait_for(_state_is("stopped"), "state=stopped")


def estop(client: BotClient) -> None:
    client.command("resume")
    _ok(client, "estop")
    client.wait_for(_state_is("stopped"), "state=stopped")


def suite(pc_silent_after_s: float | None) -> Iterator[tuple[str, Callable[[BotClient], None]]]:
    yield (
        "published snapshot validates against state.v1 or state.v2, live_mode off",
        published_snapshot,
    )
    yield "state file validates against state.v1 or state.v2", state_file
    yield "heartbeat replies ok (command.v1)", heartbeat
    yield "get_snapshot returns a state.v1 or state.v2 snapshot", get_snapshot
    yield "invalid command gets ok:false, bot keeps running", invalid_command
    yield "wrong schema_version gets ok:false, bot keeps running", wrong_schema_version
    yield "pause -> paused", pause
    yield "resume -> running (or refused while a rule is tripped)", resume
    if pc_silent_after_s is not None:
        yield (
            f"dead-man: silent {pc_silent_after_s:g} s -> pc_silent and paused",
            dead_man(pc_silent_after_s),
        )
    yield "stop -> stopped", stop
    yield "estop -> stopped", estop
