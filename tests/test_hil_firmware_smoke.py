import pytest

from mlc.hil.firmware_smoke import SAFE_LINES, SMOKE_STEPS, UnsafeLineError, run_firmware_smoke
from mlc.sim.fake_arduino import FirmwareEmulator

INPUT_COMMANDS = {"K", "D", "U", "M", "A", "C", "H", "R"}


class Recorder:
    def __init__(self, emu=None, fail_on=None, raise_on=None):
        self.emu = emu or FirmwareEmulator()
        self.sent = []
        self.fail_on = fail_on
        self.raise_on = raise_on

    def __call__(self, line):
        self.sent.append(line)
        if line == self.raise_on and self.sent.count(line) == 1:
            raise TimeoutError("no reply")
        if line == self.fail_on:
            return "garbage"
        return self.emu.process_line(line)


def test_smoke_passes_against_emulator_and_ends_released():
    rec = Recorder()
    transcript = run_firmware_smoke(rec)
    assert all(t["ok"] for t in transcript)
    assert [t["sent"] for t in transcript] == [s for s, _ in SMOKE_STEPS]
    assert transcript[-1] == {"sent": "X", "reply": "OK", "expected": "OK", "ok": True}


def test_smoke_never_sends_input_commands():
    assert not {line.split()[0] for line in SAFE_LINES} & INPUT_COMMANDS
    rec = Recorder()
    run_firmware_smoke(rec)
    assert not {line.split()[0] for line in rec.sent} & INPUT_COMMANDS


@pytest.mark.parametrize("line", ["D shift+w", "K a", "M 10 10", "A 1 1", "C L", "H L", "U w"])
def test_input_lines_are_refused_before_anything_is_sent(line):
    rec = Recorder()
    with pytest.raises(UnsafeLineError):
        run_firmware_smoke(rec, ((line, "OK"),))
    assert rec.sent == []


def test_wrong_reply_stops_the_smoke_and_still_releases():
    rec = Recorder(fail_on="P")
    transcript = run_firmware_smoke(rec)
    assert [t["sent"] for t in transcript] == ["X", "P", "X"]
    assert transcript[1]["ok"] is False
    assert transcript[-1]["ok"] is True


def test_transport_error_is_recorded_and_release_is_attempted():
    rec = Recorder(raise_on="P")
    transcript = run_firmware_smoke(rec)
    assert transcript[1]["reply"].startswith("error:")
    assert rec.sent[-1] == "X"
    assert transcript[-1]["ok"] is True


def test_release_leaves_nothing_held_even_after_a_prior_hold():
    emu = FirmwareEmulator()
    emu.process_line("D shift+w")
    assert emu.anything_held
    run_firmware_smoke(Recorder(emu))
    assert not emu.anything_held


class Interrupting(Recorder):
    def __init__(self, exc, on="P", emu=None):
        super().__init__(emu)
        self.exc = exc
        self.on = on

    def __call__(self, line):
        if line == self.on and self.on not in self.sent:
            self.sent.append(line)
            raise self.exc
        return super().__call__(line)


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), SystemExit(1)])
def test_interrupt_during_exchange_still_sends_x_and_propagates(exc):
    emu = FirmwareEmulator()
    emu.process_line("D shift+w")
    rec = Interrupting(exc, emu=emu)
    with pytest.raises(type(exc)):
        run_firmware_smoke(rec)
    assert rec.sent == ["X", "P", "X"]
    assert not emu.anything_held


def test_interrupt_on_the_first_exchange_still_sends_x():
    rec = Interrupting(KeyboardInterrupt(), on="X")
    with pytest.raises(KeyboardInterrupt):
        run_firmware_smoke(rec)
    assert rec.sent == ["X", "X"]
