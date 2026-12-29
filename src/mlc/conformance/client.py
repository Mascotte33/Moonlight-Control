from __future__ import annotations

import itertools
import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import zmq

from mlc.contract import SCHEMA_VERSION, ContractError, validate


class CheckFailed(Exception):
    pass


class LiveModeOn(CheckFailed):
    pass


class BotClient:
    def __init__(
        self, state_endpoint: str, command_endpoint: str, state_file: Path, timeout_s: float
    ) -> None:
        self.command_endpoint = command_endpoint
        self.state_file = state_file
        self.timeout_s = timeout_s
        self.live_seen = False
        self.clock_ahead_s = 0.0
        self.sent: list[dict[str, Any]] = []
        self._ids = itertools.count(1)
        self.ctx = zmq.Context()
        self.sub = self.ctx.socket(zmq.SUB)
        self.sub.setsockopt(zmq.LINGER, 0)
        self.sub.setsockopt(zmq.SUBSCRIBE, b"")
        try:
            self.sub.connect(state_endpoint)
            probe = self.ctx.socket(zmq.REQ)
            probe.setsockopt(zmq.LINGER, 0)
            probe.connect(command_endpoint)
            probe.close(linger=0)
        except zmq.ZMQError:
            self.close()
            raise

    def close(self) -> None:
        self.ctx.destroy(linger=0)

    def check_live(self, snap: dict[str, Any]) -> dict[str, Any]:
        bot = snap.get("bot") if isinstance(snap, dict) else None
        if isinstance(bot, dict) and bot.get("live_mode") is True:
            self.live_seen = True
            raise LiveModeOn("snapshot has live_mode: true; refusing to send any command")
        return snap

    def _parse_state(self, raw: bytes | str, source: str) -> dict[str, Any]:
        try:
            snap = json.loads(raw)
        except ValueError as exc:
            raise CheckFailed(f"{source} sent non-JSON: {exc}") from exc
        self.check_live(snap)
        try:
            validate("state", snap)
        except ContractError as exc:
            raise CheckFailed(f"{source} snapshot breaks state.v1 or state.v2: {exc}") from exc
        return self.check_time(snap, source)

    def check_time(self, snap: dict[str, Any], source: str) -> dict[str, Any]:
        try:
            finite = math.isfinite(snap["ts"])
        except OverflowError:
            finite = False
        if not finite:
            raise CheckFailed(f"{source} snapshot ts is {snap['ts']}, not a time")
        self.clock_ahead_s = max(self.clock_ahead_s, snap["ts"] - time.time())
        return snap

    def snapshot(self, timeout_s: float | None = None) -> dict[str, Any]:
        wait = self.timeout_s if timeout_s is None else timeout_s
        if not self.sub.poll(max(0.0, wait) * 1000):
            raise CheckFailed(f"no snapshot published within {wait:g} s")
        return self._parse_state(self.sub.recv(), "state endpoint")

    def wait_for(
        self, want: Callable[[dict[str, Any]], bool], what: str, timeout_s: float | None = None
    ) -> dict[str, Any]:
        wait = self.timeout_s if timeout_s is None else timeout_s
        deadline = time.monotonic() + wait
        last: dict[str, Any] | None = None
        while (left := deadline - time.monotonic()) > 0 and self.sub.poll(left * 1000):
            last = self._parse_state(self.sub.recv(), "state endpoint")
            if want(last):
                return last
        seen = describe(last) if last else "nothing"
        raise CheckFailed(f"no snapshot showed {what} within {wait:g} s (last: {seen})")

    def file_snapshot(self) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout_s
        error = "missing"
        while time.monotonic() < deadline:
            try:
                return self._parse_state(self.state_file.read_text(), "state file")
            except OSError as exc:
                error = str(exc)
            except LiveModeOn:
                raise
            except CheckFailed as exc:
                error = str(exc)
            time.sleep(0.05)
        raise CheckFailed(f"state file {self.state_file} unusable: {error}")

    def send(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.live_seen:
            raise LiveModeOn("live_mode was on; refusing to send any command")
        sock = self.ctx.socket(zmq.REQ)
        sock.setsockopt(zmq.LINGER, 0)
        try:
            sock.connect(self.command_endpoint)
            sock.send_json(request)
            self.sent.append(request)
            if not sock.poll(self.timeout_s * 1000):
                raise CheckFailed(f"no reply to {request.get('cmd')!r} within {self.timeout_s:g} s")
            raw = sock.recv()
        finally:
            sock.close(linger=0)
        try:
            reply = json.loads(raw)
        except ValueError as exc:
            raise CheckFailed(f"reply to {request.get('cmd')!r} is not JSON: {exc}") from exc
        try:
            validate("reply", reply)
        except ContractError as exc:
            raise CheckFailed(f"reply to {request.get('cmd')!r} breaks command.v1: {exc}") from exc
        if reply["id"] != request.get("id"):
            raise CheckFailed(f"reply id {reply['id']!r} does not match {request.get('id')!r}")
        return reply

    def request(self, cmd: str, version: int = SCHEMA_VERSION) -> dict[str, Any]:
        return {"schema_version": version, "id": f"conformance-{next(self._ids)}", "cmd": cmd}

    def command(self, cmd: str) -> dict[str, Any]:
        return self.send(self.request(cmd))


def describe(snap: dict[str, Any]) -> str:
    bot = snap.get("bot", {})
    tripped = snap.get("safety", {}).get("tripped", [])
    return f"state={bot.get('state')} tripped={tripped}"
