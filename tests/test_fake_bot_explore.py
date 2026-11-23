"""Property-based exploration of the fake bot's command socket (the Bombadil idea).

Hypothesis plays a dashboard: random sequences of commands (valid ones and
malformed requests) mixed with state steps, in every scenario. After every step
it checks the contract and the safety rules: every request gets exactly one
contract-valid reply with its id, every stop path releases all inputs,
live_mode never turns on by itself, resume is refused while a safety rule is
tripped, and a stopped or paused bot does not move.
"""

from __future__ import annotations

import time
from typing import Any

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from mlc.contract import SCHEMA_VERSION, validate
from mlc.sim.fake_bot import SCENARIOS, FakeBot

COMMANDS = ["pause", "resume", "stop", "estop", "reload_config", "get_snapshot", "heartbeat"]
STOP_PATHS = {"pause", "stop", "estop"}

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)

malformed = st.one_of(
    json_values,
    st.fixed_dictionaries(
        {"schema_version": st.sampled_from([0, 1, 2, "1"]), "id": json_values, "cmd": json_values}
    ),
    st.builds(
        lambda cmd, rid: {"schema_version": SCHEMA_VERSION, "id": rid, "cmd": cmd},
        st.sampled_from(COMMANDS),
        st.sampled_from(["", "x" * 65]),
    ),
    st.builds(
        lambda cmd, extra: {"schema_version": SCHEMA_VERSION, "id": "1", "cmd": cmd, **extra},
        st.sampled_from(COMMANDS),
        st.dictionaries(st.sampled_from(["live_mode", "force", "args"]), json_values, min_size=1),
    ),
)


class FakeBotExplorer(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.bot = FakeBot()
        self.last_seq = 0
        self.next_id = 0

    @initialize(scenario=st.sampled_from(SCENARIOS), seed=st.integers(0, 2**16))
    def start(self, scenario: str, seed: int) -> None:
        self.bot = FakeBot(scenario=scenario, seed=seed)

    def _check_reply(self, request: Any, reply: dict[str, Any]) -> None:
        validate("reply", reply)
        if isinstance(request, dict) and "id" in request:
            assert reply["id"] == str(request["id"])
        if reply.get("snapshot") is not None:
            validate("state", reply["snapshot"])
            self._check_seq(reply["snapshot"])

    def _check_seq(self, snap: dict[str, Any]) -> None:
        assert snap["seq"] > self.last_seq, "seq went backwards"
        self.last_seq = snap["seq"]

    @rule(cmd=st.sampled_from(COMMANDS))
    def command(self, cmd: str) -> None:
        self.next_id += 1
        request = {"schema_version": SCHEMA_VERSION, "id": str(self.next_id), "cmd": cmd}
        tripped_before = self.bot._tripped(time.time())
        released_before, state_before = self.bot.released_all, self.bot.state
        reply = self.bot.handle(request)
        self._check_reply(request, reply)
        assert reply["ok"] or cmd == "resume", f"{cmd} refused: {reply}"
        if cmd in STOP_PATHS:
            assert self.bot.released_all > released_before, f"{cmd} did not release all inputs"
            assert self.bot.state != "running"
        if cmd == "resume":
            if tripped_before:
                assert not reply["ok"] and self.bot.state == state_before
            elif reply["ok"]:
                assert self.bot.state == "running"

    @rule(request=malformed)
    def bad_request(self, request: Any) -> None:
        state, released = self.bot.state, self.bot.released_all
        reply = self.bot.handle(request)
        self._check_reply(request, reply)
        if not reply["ok"]:
            assert (self.bot.state, self.bot.released_all) == (state, released)

    @rule(seconds_ago=st.sampled_from([0.0, 1.0, 60.0]))
    def step(self, seconds_ago: float) -> None:
        running = self.bot.state == "running"
        pos = (self.bot.x, self.bot.y, self.bot.z)
        snap = self.bot.step(now=time.time() - seconds_ago)
        self._check_seq(snap)
        if not running:
            assert (snap["position"]["x"], snap["position"]["y"]) == pos[:2], (
                "moved while not running"
            )
        if snap["safety"]["tripped"]:
            assert snap["bot"]["state"] != "running", "running with a safety rule tripped"

    @invariant()
    def live_mode_stays_off(self) -> None:
        assert self.bot.live_mode is False


FakeBotExplorer.TestCase.settings = settings(max_examples=200, stateful_step_count=40)
TestFakeBotExplorer = FakeBotExplorer.TestCase
