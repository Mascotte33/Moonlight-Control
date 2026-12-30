import subprocess
import sys

import pytest

from mlc.hil.serial_line import SerialLine
from mlc.sim.fake_arduino import WATCHDOG_S, FirmwareEmulator


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def emu():
    clock = Clock()
    e = FirmwareEmulator(clock=clock)
    e.clock_ref = clock
    return e


@pytest.mark.parametrize(
    "line,reply",
    [
        ("P", "PONG"),
        ("X", "OK"),
        ("K f1", "OK"),
        ("K ctrl+a", "OK"),
        ("D shift", "OK"),
        ("M 10 -10", "OK"),
        ("M 4001 0", "ERR"),
        ("A 0 32767", "OK"),
        ("A -1 0", "ERR"),
        ("C L", "OK"),
        ("C M", "ERR"),
        ("", "ERR"),
        ("Q", "ERR"),
        ("K", "ERR"),
        ("K f25", "ERR"),
        ("PP", "ERR"),
        ("P extra", "ERR"),
        ("M 1.5 2", "ERR"),
    ],
)
def test_protocol_replies(emu, line, reply):
    assert emu.process_line(line) == reply


def test_release_all_clears_held(emu):
    emu.process_line("D shift+w")
    emu.process_line("H L")
    assert emu.anything_held
    emu.process_line("X")
    assert not emu.anything_held


def test_watchdog_releases_after_silence(emu):
    emu.process_line("D w")
    emu.clock_ref.t = WATCHDOG_S - 0.1
    emu.tick()
    assert emu.anything_held
    emu.clock_ref.t = WATCHDOG_S + 0.1
    emu.tick()
    assert not emu.anything_held


def test_kill_switch_releases(emu):
    emu.process_line("H R")
    emu.kill_switch = True
    emu.tick()
    assert not emu.anything_held


SLOW_LOG_FIRMWARE = """
import sys, time
from pathlib import Path

from mlc.sim.fake_arduino import main

real_open = Path.open


def slow_open(self, *args, **kwargs):
    if str(self) == sys.argv[1]:
        time.sleep(0.5)
    return real_open(self, *args, **kwargs)


Path.open = slow_open
main(["--log", sys.argv[1]])
"""


def test_a_confirmed_command_is_already_in_the_log_when_the_log_write_is_slow(tmp_path):
    log = tmp_path / "firmware.log"
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", SLOW_LOG_FIRMWARE, str(log)], stdout=subprocess.PIPE, text=True
    )
    try:
        with SerialLine(proc.stdout.readline().strip(), timeout_s=10) as port:
            assert port.exchange("X") == "OK"
            assert log.exists() and log.read_text().splitlines() == ["X -> OK"]
    finally:
        proc.terminate()
        proc.wait(5)
