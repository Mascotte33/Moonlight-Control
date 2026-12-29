import time

import pytest
from conformance_bot import StubBot

from mlc.conformance import checks
from mlc.conformance.cli import main
from mlc.sim.fake_bot import FakeBot

AFTER = 0.6
DEAD_MAN = "dead-man: silent 0.6 s -> pc_silent and paused"


def run(ipc_root, capsys, bot_after: float, declared: float = AFTER) -> tuple[int, str]:
    with StubBot(ipc_root, FakeBot(pc_silent_after_s=bot_after)) as stub:
        code = main([*stub.args, "--timeout", "2", "--pc-silent-after", str(declared)])
    return code, capsys.readouterr().out


def delay_before_dead_man(monkeypatch, seconds: float) -> None:
    resume = checks.resume

    def resume_then_stall(client):
        resume(client)
        time.sleep(seconds)

    monkeypatch.setattr(checks, "resume", resume_then_stall)


def delay_before_reading_snapshots(monkeypatch, seconds: float) -> None:
    dead_man = checks.dead_man

    def stalled_dead_man(after):
        check = dead_man(after)

        def run_check(client):
            wait_for = client.wait_for

            def stall_then_wait(*args):
                time.sleep(seconds)
                client.wait_for = wait_for
                return wait_for(*args)

            client.wait_for = stall_then_wait
            check(client)

        return run_check

    monkeypatch.setattr(checks, "dead_man", stalled_dead_man)


@pytest.mark.parametrize("stall", [0.5, 1.0])
def test_check_delayed_after_its_last_command_passes_a_good_bot(
    capsys, monkeypatch, ipc_root, stall
):
    delay_before_dead_man(monkeypatch, stall)
    code, out = run(ipc_root, capsys, AFTER)
    assert f"PASS  {DEAD_MAN}" in out, out
    assert code == 0, out


def test_check_delayed_after_its_heartbeat_passes_a_good_bot(capsys, monkeypatch, ipc_root):
    delay_before_reading_snapshots(monkeypatch, 1.0)
    code, out = run(ipc_root, capsys, AFTER)
    assert f"PASS  {DEAD_MAN}" in out, out
    assert code == 0, out


@pytest.mark.parametrize("delay", [None, delay_before_dead_man, delay_before_reading_snapshots])
def test_dead_man_firing_too_early_still_fails(capsys, monkeypatch, ipc_root, delay):
    if delay:
        delay(monkeypatch, 1.0)
    code, out = run(ipc_root, capsys, 0.4, declared=2.0)
    assert code == 1, out
    assert "FAIL  dead-man: silent 2 s -> pc_silent and paused: pc_silent after 0." in out, out
    assert "before 2 s" in out


class Replay:
    timeout_s = 0.4
    clock_ahead_s = 0.0

    def __init__(self, frames, ahead=0):
        self.frames = frames
        self.ahead = ahead

    def command(self, cmd):
        self.sent_at = time.time()
        return {"ok": True}

    def wait_for(self, want, what, timeout_s):
        for offset, tripped in self.frames:
            time.sleep(max(0, self.sent_at + offset - self.ahead - time.time()))
            snap = {
                "ts": self.sent_at + offset,
                "bot": {"state": "paused"},
                "safety": {"tripped": ["pc_silent"] if tripped else []},
            }
            self.clock_ahead_s = max(self.clock_ahead_s, snap["ts"] - time.time())
            if want(snap):
                return snap
        raise checks.CheckFailed(f"no snapshot showed {what}")


def test_trip_left_over_from_before_the_heartbeat_is_not_counted():
    checks.dead_man(AFTER)(Replay([(-0.1, False), (0.001, True), (0.1, False), (0.62, True)]))


def test_untripped_snapshot_older_than_the_heartbeat_does_not_arm_the_check():
    client = Replay([(-0.1, False), (0.001, True)])
    with pytest.raises(checks.CheckFailed, match="no snapshot showed"):
        checks.dead_man(AFTER)(client)


def test_early_trip_hidden_by_a_bot_clock_that_runs_ahead_fails():
    client = Replay([(0.5, False), (0.7, True)], ahead=0.5)
    with pytest.raises(checks.CheckFailed, match="in the future"):
        checks.dead_man(AFTER)(client)
