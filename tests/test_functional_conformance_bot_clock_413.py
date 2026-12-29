import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from conformance_bot import StubBot

from mlc.sim.fake_bot import FakeBot

DEAD_MAN = "dead-man: silent 2 s -> pc_silent and paused"


def run_check(ipc_root, bot_after: float, shift, frozen_s: float = 0) -> tuple[int, str, StubBot]:
    proc: list[subprocess.Popen] = []
    seen: list[str] = []
    bot = FakeBot(pc_silent_after_s=bot_after)

    def publish(snap):
        return json.dumps({**snap, "ts": shift(snap["ts"])}).encode()

    def reply(raw, stub_bot):
        request = json.loads(raw)
        out = json.dumps(stub_bot.handle(request)).encode()
        if frozen_s and request.get("cmd") == "heartbeat" and "resume" in seen:
            if "frozen" not in seen:
                seen.append("frozen")
                os.kill(proc[0].pid, signal.SIGSTOP)
                threading.Timer(frozen_s, proc[0].send_signal, [signal.SIGCONT]).start()
        seen.append(request.get("cmd"))
        return out

    with StubBot(ipc_root, bot, publish=publish, reply=reply) as stub:
        proc.append(
            subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [str(Path(sys.executable).with_name("mlc-contract-check")), *stub.args]
                + ["--timeout", "3", "--pc-silent-after", "2"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        )
        try:
            out, _ = proc[0].communicate(timeout=40)
        finally:
            proc[0].kill()
            proc[0].wait()
    return proc[0].returncode, out, stub


@pytest.mark.parametrize("bot_after", [0.4, 2.0])
@pytest.mark.parametrize(
    "shift", [lambda ts: ts + 1.5, lambda ts: ts * 1000], ids=["fast-clock", "milliseconds"]
)
def test_bot_clock_that_runs_ahead_fails_the_dead_man_check(ipc_root, bot_after, shift):
    code, out, stub = run_check(ipc_root, bot_after, shift)
    assert "in the future" in out, out
    assert code == 1, out
    assert "PASS  final pause" in out, out
    assert stub.commands()[-1] == "pause"
    assert stub.bot.state != "running"


@pytest.mark.parametrize("ahead", [0.0, 0.05])
def test_clock_within_the_tolerance_passes_a_good_bot(ipc_root, ahead):
    code, out, _ = run_check(ipc_root, 2.0, lambda ts: ts + ahead)
    assert f"PASS  {DEAD_MAN}" in out, out
    assert code == 0, out


@pytest.mark.parametrize("ahead", [0.0, 0.05])
def test_clock_within_the_tolerance_does_not_hide_an_early_trip(ipc_root, ahead):
    code, out, _ = run_check(ipc_root, 0.4, lambda ts: ts + ahead)
    assert f"FAIL  {DEAD_MAN}: pc_silent after 0." in out, out
    assert code == 1, out


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_non_finite_ts_does_not_hide_an_early_trip(ipc_root, value):
    code, out, _ = run_check(ipc_root, 0.4, lambda ts: float(value))
    assert code == 1, out
    assert "not a time" in out, out


def test_fast_clock_does_not_hide_an_early_trip_when_the_check_process_is_frozen(ipc_root):
    code, out, _ = run_check(ipc_root, 0.4, lambda ts: ts + 0.8, frozen_s=1.5)
    assert code == 1, out
    assert "in the future" in out, out
