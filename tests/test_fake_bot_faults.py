import json
import signal
import subprocess
import sys
import time

import pytest

from mlc.contract import SCHEMA_VERSION
from mlc.sim.fake_bot import FakeBot
from mlc.sim.fault_file import read_fault, safety_rules
from mlc.sim.release_on_exit import release_on_exit


def request(cmd):
    return {"schema_version": SCHEMA_VERSION, "id": f"t-{cmd}", "cmd": cmd}


def bot_with(tmp_path):
    calls = []
    path = tmp_path / "fault"
    return FakeBot(release_inputs=lambda: calls.append("X"), fault_file=path), path, calls


def test_error_fault_releases_once_and_holds_until_removed_and_resumed(tmp_path):
    bot, path, calls = bot_with(tmp_path)
    assert bot.step()["bot"]["state"] == "running"
    path.write_text("error\n")
    assert [bot.step()["bot"]["state"] for _ in range(3)] == ["error"] * 3
    assert calls == ["X"]
    assert bot.handle(request("resume"))["ok"] is False
    path.unlink()
    assert bot.step()["bot"]["state"] == "error"
    assert bot.handle(request("resume"))["ok"] is True
    assert bot.step()["bot"]["state"] == "running"


@pytest.mark.parametrize("rule", sorted(safety_rules()))
def test_every_safety_rule_can_be_tripped_and_releases(tmp_path, rule):
    bot, path, calls = bot_with(tmp_path)
    path.write_text(rule)
    snap = bot.step()
    assert snap["safety"]["tripped"] == [rule]
    assert snap["bot"]["state"] == "paused"
    assert calls == ["X"]
    assert bot.handle(request("resume"))["ok"] is False
    path.unlink()
    assert bot.handle(request("resume"))["ok"] is True
    assert bot.step()["safety"]["tripped"] == []


def test_a_rule_tripped_by_the_scenario_and_the_file_is_listed_once(tmp_path):
    path = tmp_path / "fault"
    path.write_text("black_frame")
    bot = FakeBot(scenario="black_frame", fault_file=path)
    assert bot.step()["safety"]["tripped"] == ["black_frame"]


@pytest.mark.parametrize("text", ["", "typo", "error error"])
def test_unknown_fault_is_refused(tmp_path, text):
    path = tmp_path / "fault"
    path.write_text(text)
    with pytest.raises(ValueError, match="unknown fault"):
        read_fault(path)


def poll(probe, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out; last value {value!r}")


@pytest.fixture
def live_bot(ipc_root):
    log = ipc_root / "firmware.log"
    arduino = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "mlc.sim.fake_arduino", "--log", str(log)],
        stdout=subprocess.PIPE,
        text=True,
    )
    bot = None
    try:
        tty = arduino.stdout.readline().strip()
        state = ipc_root / "state.json"
        bot = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "mlc.sim.fake_bot", "--serial", tty]
            + ["--state-endpoint", f"ipc://{ipc_root}/telemetry"]
            + ["--command-endpoint", f"ipc://{ipc_root}/command"]
            + ["--state-file", str(state), "--fault-file", str(ipc_root / "fault")],
            stderr=subprocess.PIPE,
            text=True,
        )
        poll(state.exists)
        assert json.loads(state.read_text())["bot"]["live_mode"] is False
        assert not log.exists()
        yield bot, log, ipc_root
    finally:
        for proc in (bot, arduino):
            if proc:
                proc.kill()
                proc.communicate()


@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_a_signal_makes_the_bot_process_release_before_it_exits(live_bot, sig, code):
    bot, log, _ = live_bot
    bot.send_signal(sig)
    assert bot.wait(15) == code
    assert log.read_text().splitlines() == ["X -> OK"]


def test_a_crash_of_the_bot_loop_releases_all_inputs(live_bot):
    bot, log, root = live_bot
    staged = root / "staged"
    staged.write_text("typo")
    staged.replace(root / "fault")
    assert bot.wait(15) == 1
    assert "unknown fault" in bot.stderr.read()
    assert log.read_text().splitlines() == ["X -> OK"]


def test_sigterm_during_a_release_still_releases_again_and_a_second_one_is_ignored():
    calls = []

    def release():
        signal.raise_signal(signal.SIGTERM)
        calls.append("X")

    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    with pytest.raises(SystemExit) as exited, release_on_exit(release):
        signal.raise_signal(signal.SIGTERM)
        calls.append("not reached")
    assert exited.value.code == 143
    assert calls == ["X"]
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


def test_a_failed_release_on_exit_is_reported(capsys):
    with release_on_exit(lambda: "release all failed: port gone"):
        pass
    assert "release all failed: port gone" in capsys.readouterr().err
