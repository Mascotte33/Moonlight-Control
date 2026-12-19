import fcntl
import os
import signal
import subprocess
import time

import pytest
from firmware_flash_bench import SCRIPT, Bench


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    started = time.monotonic()
    yield b
    b.close()
    assert time.monotonic() - started < 10


@pytest.fixture
def bench_without_bootloader(tmp_path):
    b = Bench(tmp_path, bootloader=False)
    yield b
    b.close()


def test_script_runs_isolated_with_system_python():
    assert SCRIPT.read_text().startswith("#!/usr/bin/python3 -I\n")


def test_ok_flash_stops_releases_flashes_verifies_and_starts(bench):
    done = bench.run()
    assert done.returncode == 0, done.stderr
    assert "answered PONG" in done.stdout
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active", "start"]
    assert all(
        c[1] == "--user" and c[-1] == "moonlight-bot" for c in bench.calls() if c[0] == "systemctl"
    )
    assert bench.firmware() == ["X -> OK", "P -> PONG"]
    [avrdude] = bench.avrdude_calls()
    assert avrdude[1:7] == [
        "-p",
        "atmega32u4",
        "-c",
        "avr109",
        "-P",
        str(bench.boot_dir / "ttyACM9"),
    ]
    assert avrdude[-1] == f"flash:w:{bench.hex}:i"
    order = [c[0] if c[0] == "avrdude" else c[-2] for c in bench.calls()]
    assert order == ["is-active", "stop", "is-active", "avrdude", "start"]


def test_missing_hex_refuses_before_any_change(bench):
    bench.hex.unlink()
    done = bench.run()
    assert done.returncode == 2
    assert "is missing; nothing flashed" in done.stderr
    assert bench.calls() == []
    assert bench.firmware() == []


def test_busy_port_refuses_before_any_change(bench):
    holder = os.open(bench.tty, os.O_RDWR | os.O_NOCTTY)
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        done = bench.run()
    finally:
        os.close(holder)
    assert done.returncode == 3
    assert "busy (flock held); nothing flashed" in done.stderr
    assert bench.calls() == []
    assert bench.firmware() == []


def test_missing_port_refuses_before_any_change(bench):
    bench.port.unlink()
    done = bench.run()
    assert done.returncode == 2
    assert bench.calls() == []


@pytest.mark.parametrize("state", ["active", "deactivating", "activating", "reloading", ""])
def test_bot_that_does_not_stop_refuses_without_touching_the_board(bench, state):
    done = bench.run(STUB_STATE=state)
    assert done.returncode == 9
    assert "moonlight-bot did not stop" in done.stderr
    assert "nothing flashed" in done.stderr
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    assert bench.firmware() == []
    assert bench.avrdude_calls() == []


def test_failing_stop_command_refuses_without_touching_the_board(bench):
    done = bench.run(STUB_STOP_RC="1")
    assert done.returncode == 9
    assert bench.systemctl_verbs() == ["is-active", "stop"]
    assert bench.firmware() == []
    assert bench.avrdude_calls() == []


def test_missing_systemctl_refuses_without_touching_the_board(bench):
    done = bench.run("--systemctl", str(bench.tmp / "no-such-systemctl"))
    assert done.returncode == 9
    assert bench.firmware() == []
    assert bench.avrdude_calls() == []


def test_no_pong_after_flash_is_not_verified_and_bot_stays_stopped(bench):
    done = bench.run(STUB_AVRDUDE="silent")
    assert done.returncode == 8
    assert "firmware NOT verified" in done.stderr
    assert "start" not in bench.systemctl_verbs()
    assert bench.firmware() == ["X -> OK"]


def test_port_that_never_returns_is_not_verified_and_bot_stays_stopped(bench):
    done = bench.run(STUB_AVRDUDE="vanish")
    assert done.returncode == 7
    assert "did not come back within 2 s; firmware NOT verified" in done.stderr
    assert "start" not in bench.systemctl_verbs()


def test_failing_avrdude_is_not_verified_and_bot_stays_stopped(bench):
    done = bench.run(STUB_AVRDUDE="fail")
    assert done.returncode == 6
    assert "avrdude exited 1; firmware NOT verified" in done.stderr
    assert "start" not in bench.systemctl_verbs()
    assert bench.firmware() == ["X -> OK"]


def test_missing_avrdude_is_not_verified_and_bot_stays_stopped(bench):
    done = bench.run("--avrdude", str(bench.tmp / "no-such-avrdude"))
    assert done.returncode == 6
    assert "firmware NOT verified" in done.stderr
    assert "start" not in bench.systemctl_verbs()


def test_no_bootloader_port_is_not_verified_and_bot_stays_stopped(bench_without_bootloader):
    bench = bench_without_bootloader
    done = bench.run("--bootloader-timeout", "0.5")
    assert done.returncode == 5
    assert "no bootloader port within 0.5 s; firmware NOT verified" in done.stderr
    assert bench.avrdude_calls() == []
    assert "start" not in bench.systemctl_verbs()


def test_firmware_without_ok_to_x_refuses_before_the_touch(bench):
    bench.port.unlink()
    bench.port.symlink_to(bench.silent)
    done = bench.run()
    assert done.returncode == 4
    assert "to X, not OK; moonlight-bot left stopped; nothing flashed" in done.stderr
    assert bench.avrdude_calls() == []
    assert "start" not in bench.systemctl_verbs()


def test_bot_that_does_not_start_after_a_verified_flash_exits_non_zero(bench):
    done = bench.run(STUB_START_RC="1")
    assert done.returncode == 10
    assert "firmware verified but moonlight-bot did not start" in done.stderr
    assert bench.firmware() == ["X -> OK", "P -> PONG"]


@pytest.mark.parametrize("flag", ["--bootloader-timeout", "--return-timeout", "--reply-timeout"])
@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "soon"])
def test_bad_timeouts_refuse_before_any_change(bench, flag, value):
    done = bench.run(flag, value)
    assert done.returncode == 2
    assert flag in done.stderr
    assert bench.calls() == []
    assert bench.firmware() == []


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_during_flash_exits_non_zero_and_bot_stays_stopped(bench, sig):
    proc = subprocess.Popen(  # noqa: S603 - test argv
        bench.argv(),
        env={**bench.env, "STUB_AVRDUDE": "hang"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    pid_file = bench.calls_log.with_name(bench.calls_log.name + ".pid")
    deadline = time.monotonic() + 5
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    proc.send_signal(sig)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert bench.firmware() == ["X -> OK"]
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    avrdude = int(pid_file.read_text())
    deadline = time.monotonic() + 2
    while os.path.exists(f"/proc/{avrdude}") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not os.path.exists(f"/proc/{avrdude}")


def test_bot_that_was_inactive_is_not_started_after_the_flash(bench):
    done = bench.run(STUB_BEFORE="inactive")
    assert done.returncode == 0, done.stderr
    assert "was not running before the flash; left stopped" in done.stdout
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    assert bench.firmware() == ["X -> OK", "P -> PONG"]
    assert len(bench.avrdude_calls()) == 1


def test_signal_between_flash_and_start_leaves_bot_stopped_with_inputs_released(bench):
    proc = subprocess.Popen(  # noqa: S603 - test argv
        bench.argv(),
        env={**bench.env, "STUB_START_HANG": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    pid_file = bench.calls_log.with_name(bench.calls_log.name + ".pid")
    deadline = time.monotonic() + 10
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert bench.firmware() == ["X -> OK", "P -> PONG"]
    assert len(bench.avrdude_calls()) == 1
    start = int(pid_file.read_text())
    deadline = time.monotonic() + 2
    while os.path.exists(f"/proc/{start}") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not os.path.exists(f"/proc/{start}")
