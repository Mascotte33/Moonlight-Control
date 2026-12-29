import json
import time

import pytest
from conformance_bot import StubBot
from test_functional_conformance_bot_clock_413 import DEAD_MAN, run_check

from mlc.conformance.client import BotClient, CheckFailed
from mlc.sim.fake_bot import FakeBot


def ends_paused(out: str, stub: StubBot) -> bool:
    return (
        "PASS  final pause" in out
        and stub.commands()[-1] == "pause"
        and stub.bot.state != "running"
    )


def test_frozen_check_names_the_fast_clock_as_the_reason(ipc_root):
    code, out, stub = run_check(ipc_root, 0.4, lambda ts: ts + 0.8, frozen_s=1.5)
    assert f"FAIL  {DEAD_MAN}: snapshot ts was 0." in out, out
    assert "in the future" in out, out
    assert code == 1, out
    assert ends_paused(out, stub), out


@pytest.mark.parametrize("ahead", [0.0, 0.05])
def test_frozen_check_still_passes_a_good_bot(ipc_root, ahead):
    code, out, stub = run_check(ipc_root, 2.0, lambda ts: ts + ahead, frozen_s=1.5)
    assert f"PASS  {DEAD_MAN}" in out, out
    assert code == 0, out
    assert ends_paused(out, stub), out


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 10**400])
def test_ts_that_is_not_a_time_fails_and_still_pauses_the_bot(ipc_root, value):
    code, out, stub = run_check(ipc_root, 0.4, lambda ts: value)
    assert code == 1, out
    assert "PASS  " not in out, out
    assert stub.commands() == ["pause"]
    assert stub.bot.state == "paused"


def client_for(stub: StubBot) -> BotClient:
    state, command, file = stub.args[1::2][:3]
    return BotClient(state, command, file, 1.0)


def test_offset_is_kept_after_the_clock_is_corrected(ipc_root):
    with StubBot(ipc_root, FakeBot()) as stub:
        client = client_for(stub)
        try:
            snap = client.snapshot()
            client._parse_state(json.dumps({**snap, "ts": time.time() + 5}), "state file")
            client._parse_state(json.dumps({**snap, "ts": time.time() - 5}), "state endpoint")
            assert 4 < client.clock_ahead_s <= 5
            with pytest.raises(CheckFailed, match="state file snapshot ts is nan"):
                client._parse_state(json.dumps({**snap, "ts": float("nan")}), "state file")
        finally:
            client.close()
