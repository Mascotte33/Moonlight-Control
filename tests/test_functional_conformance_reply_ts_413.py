import json
import subprocess
import sys
from pathlib import Path

import pytest
from conformance_bot import StubBot

from mlc.sim.fake_bot import FakeBot

DEAD_MAN = "dead-man: silent 2 s -> pc_silent and paused"
GET_SNAPSHOT = "get_snapshot returns a state.v1 or state.v2 snapshot"
NOT_A_TIME = [float("nan"), float("inf"), float("-inf"), 10**400, -(10**400), 10**5000]


@pytest.fixture(autouse=True)
def no_int_digit_limit():
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    yield
    sys.set_int_max_str_digits(limit)


def run_check(ipc_root, bot_after=2.0, reply_change=None, publish_change=None):
    def reply(raw, bot):
        out = bot.handle(json.loads(raw))
        if reply_change and json.loads(raw).get("cmd") == "get_snapshot":
            reply_change(out["snapshot"])
        return json.dumps(out).encode()

    def publish(snap):
        body = json.loads(json.dumps(snap))
        if publish_change:
            publish_change(body)
        return json.dumps(body).encode()

    bot = FakeBot(pc_silent_after_s=bot_after)
    with StubBot(ipc_root, bot, publish=publish, reply=reply) as stub:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [str(Path(sys.executable).with_name("mlc-contract-check")), *stub.args]
            + ["--timeout", "3", "--pc-silent-after", "2"],
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
    return proc.returncode, proc.stdout + proc.stderr, stub


def set_ts(value):
    return lambda snap: snap.update(ts=value)


def shift_ts(ahead):
    return lambda snap: snap.update(ts=snap["ts"] + ahead)


@pytest.mark.parametrize("value", NOT_A_TIME, ids=lambda v: str(type(v).__name__))
def test_get_snapshot_ts_that_is_not_a_time_is_a_fail_line_and_pauses(ipc_root, value):
    code, out, stub = run_check(ipc_root, reply_change=set_ts(value))
    assert code == 1, out
    assert "Traceback" not in out, out
    assert "FAIL  get_snapshot" in out, out
    assert stub.commands()[-1] == "pause"
    assert stub.bot.state != "running"


@pytest.mark.parametrize("value", NOT_A_TIME, ids=lambda v: str(type(v).__name__))
def test_published_ts_that_is_not_a_time_is_a_fail_line_and_pauses(ipc_root, value):
    code, out, stub = run_check(ipc_root, publish_change=set_ts(value))
    assert code == 1, out
    assert "Traceback" not in out, out
    assert "FAIL  published snapshot" in out, out
    assert stub.commands()[-1] == "pause"
    assert stub.bot.state != "running"


@pytest.mark.parametrize("bot_after", [0.4, 2.0])
def test_clock_ahead_only_in_get_snapshot_fails_the_dead_man_check(ipc_root, bot_after):
    code, out, stub = run_check(ipc_root, bot_after, reply_change=shift_ts(5))
    assert f"PASS  {GET_SNAPSHOT}" in out, out
    assert f"FAIL  {DEAD_MAN}: snapshot ts was " in out, out
    assert "in the future" in out, out
    assert code == 1, out
    assert "PASS  final pause" in out, out
    assert stub.commands()[-1] == "pause"


@pytest.mark.parametrize("ahead", [-5.0, 0.0, 0.05])
def test_get_snapshot_clock_not_ahead_passes_a_good_bot(ipc_root, ahead):
    code, out, _ = run_check(ipc_root, reply_change=shift_ts(ahead))
    assert f"PASS  {DEAD_MAN}" in out, out
    assert code == 0, out


def test_live_mode_in_get_snapshot_wins_over_a_bad_ts(ipc_root):
    def live_and_bad(snap):
        snap["ts"] = 10**400
        snap["bot"]["live_mode"] = True

    code, out, stub = run_check(ipc_root, reply_change=live_and_bad)
    assert code != 0, out
    assert "live_mode" in out, out
    assert "Traceback" not in out, out
    assert stub.commands()[-1] == "get_snapshot"
