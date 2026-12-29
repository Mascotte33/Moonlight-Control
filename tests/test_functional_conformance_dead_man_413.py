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

AFTER = 0.6


def run_against_stub(ipc_root, declared: float, bot: FakeBot, on_dead_man_heartbeat):
    proc: list[subprocess.Popen] = []
    seen: list[str] = []

    def reply(raw, stub_bot):
        request = json.loads(raw)
        out = json.dumps(stub_bot.handle(request)).encode()
        if request.get("cmd") == "heartbeat" and "resume" in seen and "fired" not in seen:
            seen.append("fired")
            on_dead_man_heartbeat(proc[0])
        seen.append(request.get("cmd"))
        return out

    with StubBot(ipc_root, bot, reply=reply) as stub:
        proc.append(
            subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [str(Path(sys.executable).with_name("mlc-contract-check")), *stub.args]
                + ["--timeout", "5", "--pc-silent-after", str(declared)],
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
    assert "fired" in seen, out
    return proc[0].returncode, out, stub


def freeze(seconds: float):
    def stop_then_continue(proc):
        os.kill(proc.pid, signal.SIGSTOP)
        threading.Timer(seconds, proc.send_signal, [signal.SIGCONT]).start()

    return stop_then_continue


def test_check_process_frozen_after_its_heartbeat_passes_a_good_bot(ipc_root):
    bot = FakeBot(pc_silent_after_s=AFTER)
    code, out, _ = run_against_stub(ipc_root, AFTER, bot, freeze(1.5))
    assert "PASS  dead-man: silent 0.6 s -> pc_silent and paused" in out, out
    assert code == 0, out


def test_frozen_check_process_still_fails_a_dead_man_that_fires_too_early(ipc_root):
    bot = FakeBot(pc_silent_after_s=0.4)
    code, out, _ = run_against_stub(ipc_root, 2.0, bot, freeze(1.5))
    assert "FAIL  dead-man: silent 2 s -> pc_silent and paused: pc_silent after 0." in out, out
    assert code == 1, out
    assert bot.state != "running"


def test_bot_without_a_dead_man_still_fails(ipc_root):
    bot = FakeBot(pc_silent_after_s=None)
    code, out, _ = run_against_stub(ipc_root, AFTER, bot, lambda proc: None)
    assert "FAIL  dead-man: silent 0.6 s" in out, out
    assert "no snapshot showed pc_silent and state=paused" in out, out
    assert code == 1, out


@pytest.mark.parametrize(
    ("sig", "code", "line"),
    [(signal.SIGTERM, 143, "TERMINATED"), (signal.SIGINT, 130, "INTERRUPTED")],
)
def test_interrupt_during_the_dead_man_wait_leaves_the_bot_paused(ipc_root, sig, code, line):
    bot = FakeBot(pc_silent_after_s=30.0)
    got, out, stub = run_against_stub(
        ipc_root, 30.0, bot, lambda proc: threading.Timer(0.5, proc.send_signal, [sig]).start()
    )
    assert got == code, out
    assert line in out, out
    assert "PASS  final pause" in out, out
    assert stub.commands()[-1] == "pause"
    assert bot.state == "paused"
