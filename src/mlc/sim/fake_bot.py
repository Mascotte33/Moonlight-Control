"""Fake Moonlight bot: publishes contract-valid state snapshots and answers commands.

Lets the agent, dashboard and tests run without the game, the machine or the Arduino.

  PUB  <state_endpoint>    full state snapshot (JSON) every 1/rate seconds
  REP  <command_endpoint>  command.v1 requests -> reply
  file <state_file>        latest snapshot, written atomically

Scenarios are deterministic for a given seed so tests can assert on them.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mlc.contract import SCHEMA_VERSION, STATE_VERSIONS, ContractError, validate
from mlc.hil.serial_line import SerialLine, SerialTimeoutError
from mlc.sim.fake_character import FakeCharacter
from mlc.sim.fault_file import ERROR, read_fault
from mlc.sim.release_on_exit import release_on_exit

SKILLS_CLOSED = "skills_closed"
OLD_BOT = "old_bot"
SCENARIOS = (
    "hunt",
    "low_hp",
    "stuck",
    "black_frame",
    "arduino_lost",
    SKILLS_CLOSED,
    OLD_BOT,
)


@dataclass
class FakeBot:
    scenario: str = "hunt"
    seed: int = 0
    pc_silent_after_s: float | None = None
    state: str = "running"
    live_mode: bool = False
    seq: int = 0
    started: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    released_all: int = 0
    release_inputs: Callable[[], None] | None = None
    fault_file: Path | None = None

    def __post_init__(self) -> None:
        if self.scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {self.scenario!r}")
        self.rng = random.Random(self.seed)  # noqa: S311 - simulation only
        self.x, self.y, self.z = 32000, 32000, 7
        self.hp = 100.0
        self.character = FakeCharacter()

    # ---- simulation -------------------------------------------------------
    def _tripped(self, now: float) -> list[str]:
        tripped = []
        if self.scenario == "black_frame":
            tripped.append("black_frame")
        if self.scenario == "arduino_lost":
            tripped.append("arduino_disconnected")
        if self.scenario == "stuck" and self.seq > 20:
            tripped.append("stuck")
        if self.hp < 25:
            tripped.append("hp_critical")
        if (
            self.pc_silent_after_s is not None
            and now - self.last_heartbeat > self.pc_silent_after_s
        ):
            tripped.append("pc_silent")
        fault = read_fault(self.fault_file)
        if fault not in (None, ERROR, *tripped):
            tripped.append(fault)
        return tripped

    def step(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        self.seq += 1
        if self.state == "running":
            if self.scenario != "stuck":
                self.x += self.rng.choice((-1, 0, 1))
                self.y += self.rng.choice((-1, 0, 1))
            drop = 3.0 if self.scenario == "low_hp" else 1.0
            self.hp = max(0.0, min(100.0, self.hp - self.rng.uniform(0, drop) + 0.6))
            self.character.hunt()
        if self.state != "error" and read_fault(self.fault_file) == ERROR:
            self.state = "error"
            self._release()
        tripped = self._tripped(now)
        if tripped and self.state == "running":
            self._pause()
        uptime_s = round(max(0.0, now - self.started), 3)
        snap = {
            "schema_version": 1 if self.scenario == OLD_BOT else STATE_VERSIONS[-1],
            "seq": self.seq,
            "ts": now,
            "bot": {
                "state": self.state,
                "uptime_s": uptime_s,
                "live_mode": self.live_mode,
                "version": "fake-0.1.0",
            },
            "vitals": {
                "hp_pct": round(self.hp, 1),
                "mana_pct": round(self.rng.uniform(40, 100), 1),
                "cap": 420.0,
                "conditions": ["poison"] if self.scenario == "low_hp" else [],
            },
            "position": {"x": self.x, "y": self.y, "z": self.z, "confidence": 0.9},
            "activity": {"kind": "fighting" if self.state == "running" else "idle", "target": None},
            "loop": {"tick_ms_p50": 31.0, "tick_ms_p95": 44.0, "ticks_per_s": 20.0},
            "safety": {
                "tripped": tripped,
                "arduino_connected": self.scenario != "arduino_lost",
            },
        }
        if self.scenario != OLD_BOT:
            snap |= self._version_2_fields(uptime_s)
        return validate("state", snap)

    def _version_2_fields(self, uptime_s: float) -> dict[str, Any]:
        if self.scenario == SKILLS_CLOSED:
            return {"character": self.character.unread(), "supplies_low": None}
        return {
            "character": self.character.read(uptime_s),
            "supplies_low": self.scenario == "low_hp",
        }

    # ---- commands ---------------------------------------------------------
    def _release(self) -> str | None:
        self.released_all += 1
        if self.release_inputs is None:
            return None
        try:
            self.release_inputs()
        except (OSError, SerialTimeoutError) as exc:
            return f"release all failed: {exc}"
        return None

    def _pause(self) -> str | None:
        self.state = "paused"
        return self._release()

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        rid = str(request.get("id", "")) if isinstance(request, dict) else ""
        try:
            validate("command", request)
        except ContractError as exc:
            return {"schema_version": SCHEMA_VERSION, "id": rid, "ok": False, "error": str(exc)}
        cmd = request["cmd"]
        self.last_heartbeat = time.time()
        reply: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "id": rid, "ok": True}
        failure = None
        if cmd == "pause":
            failure = self._pause()
        elif cmd == "resume":
            if self._tripped(time.time()):
                reply.update(ok=False, error="safety rule active")
            elif read_fault(self.fault_file) == ERROR:
                reply.update(ok=False, error="bot error active")
            else:
                self.state = "running"
        elif cmd in ("stop", "estop"):
            self.state = "stopped"
            failure = self._release()
        elif cmd == "get_snapshot":
            reply["snapshot"] = self.step()
        if failure:
            reply.update(ok=False, error=failure)
        return validate("reply", reply)


def _expect_ok(reply: str) -> None:
    if reply != "OK":
        raise OSError(f"firmware answered {reply!r} to X")


def write_state_file(path: Path, snap: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap))
    os.replace(tmp, path)


def default_runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"  # noqa: S108
    return Path(base) / "moonlight"


def _serve(bot: FakeBot, ctx: Any, args: argparse.Namespace) -> None:  # pragma: no cover
    import zmq

    pub = ctx.socket(zmq.PUB)
    pub.setsockopt(zmq.SNDHWM, 10)  # never block the bot on a slow subscriber
    pub.bind(args.state_endpoint)
    rep = ctx.socket(zmq.REP)
    rep.bind(args.command_endpoint)
    poller = zmq.Poller()
    poller.register(rep, zmq.POLLIN)
    period = 1.0 / args.rate
    next_tick = time.monotonic()
    while True:
        timeout = max(0.0, next_tick - time.monotonic())
        if dict(poller.poll(timeout * 1000)).get(rep):
            try:
                request = json.loads(rep.recv())
            except ValueError:
                request = {}
            rep.send_json(bot.handle(request))
            continue
        snap = bot.step()
        pub.send_json(snap, zmq.NOBLOCK)
        write_state_file(args.state_file, snap)
        next_tick += period


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - process wrapper
    import zmq

    run_dir = default_runtime_dir()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scenario", choices=SCENARIOS, default="hunt")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--rate", type=float, default=5.0, help="snapshots per second")
    p.add_argument("--state-endpoint", default=f"ipc://{run_dir}/telemetry")
    p.add_argument("--command-endpoint", default=f"ipc://{run_dir}/command")
    p.add_argument("--state-file", type=Path, default=run_dir / "state.json")
    p.add_argument("--pc-silent-after", type=float, default=None, help="dead-man, seconds")
    p.add_argument("--serial", default=None, help="firmware port; every release sends X")
    p.add_argument(
        "--fault-file",
        type=Path,
        default=None,
        help="while it exists, its text (error or a safety rule) is the active fault",
    )
    args = p.parse_args(argv)

    args.state_file.parent.mkdir(parents=True, exist_ok=True)
    bot = FakeBot(scenario=args.scenario, seed=args.seed, pc_silent_after_s=args.pc_silent_after)
    bot.fault_file = args.fault_file
    if args.serial:
        line = SerialLine(args.serial)
        bot.release_inputs = lambda: _expect_ok(line.exchange("X"))
    ctx = zmq.Context()
    try:
        with release_on_exit(bot._release):
            _serve(bot, ctx, args)
    finally:
        ctx.destroy(linger=0)


if __name__ == "__main__":  # pragma: no cover
    main()
