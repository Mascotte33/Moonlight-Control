import os
import signal

import pytest

from mlc.hil import smoke
from mlc.hil.sigterm import TerminatedError, sigterm_raises
from mlc.sim.fake_arduino import FirmwareEmulator

LOG: list[str] = []


class FakeLine:
    def __init__(self, trigger):
        self.emu = FirmwareEmulator()
        self.emu.process_line("D shift+w")
        self.trigger = trigger
        LOG.clear()

    def exchange(self, line):
        LOG.append(line)
        if line == "P" and LOG.count("P") == 1 and self.trigger:
            self.trigger()
        return self.emu.process_line(line)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        LOG.append("held" if self.emu.anything_held else "close")


def _sigterm():
    os.kill(os.getpid(), signal.SIGTERM)


def _interrupt():
    raise KeyboardInterrupt


def _error():
    raise RuntimeError("port vanished")


def _run_with(monkeypatch, tmp_path, trigger):
    monkeypatch.setattr(
        smoke, "live_mode_off", lambda url: {"check": "live_mode_off", "ok": True, "detail": "x"}
    )
    monkeypatch.setattr(
        smoke, "port_present", lambda port: {"check": "port_present", "ok": True, "detail": "x"}
    )
    usage = {"check": "x", "ok": True, "detail": "x", "reason": None, "use_count": 2}
    for name in ("port_free", "own_open_counted", "own_open_released", "only_own_open"):
        monkeypatch.setattr(smoke, name, lambda port, *own_count: usage)
    monkeypatch.setattr(smoke, "SerialLine", lambda port, timeout: FakeLine(trigger))
    smoke.main(["--out", str(tmp_path / "hil"), "--skip-session-checks"])


@pytest.mark.parametrize(
    ("trigger", "raised"),
    [(_sigterm, TerminatedError), (_interrupt, KeyboardInterrupt)],
    ids=["sigterm", "keyboard-interrupt"],
)
def test_signal_during_exchange_sends_x_before_closing_the_port(
    monkeypatch, tmp_path, trigger, raised
):
    with pytest.raises(raised):
        _run_with(monkeypatch, tmp_path, trigger)
    assert LOG == ["X", "P", "X", "close"]


@pytest.mark.parametrize(("trigger", "code"), [(None, 0), (_error, 1)], ids=["normal", "exception"])
def test_normal_and_exception_paths_end_with_x_before_close(monkeypatch, tmp_path, trigger, code):
    with pytest.raises(SystemExit) as exc:
        _run_with(monkeypatch, tmp_path, trigger)
    assert exc.value.code == code
    assert LOG[-2:] == ["X", "close"]


def test_sigterm_handler_is_restored_after_the_smoke():
    before = signal.getsignal(signal.SIGTERM)
    with sigterm_raises():
        assert signal.getsignal(signal.SIGTERM) is not before
    assert signal.getsignal(signal.SIGTERM) is before


def test_signal_during_the_probe_closes_the_port_and_writes_nothing(monkeypatch):
    line = FakeLine(None)
    monkeypatch.setattr(smoke, "port_free", lambda port: {"ok": True})
    monkeypatch.setattr(smoke, "own_open_counted", lambda port: _sigterm())
    monkeypatch.setattr(smoke, "SerialLine", lambda port, timeout: line)
    with pytest.raises(TerminatedError), sigterm_raises():
        smoke.probe_own_open("/dev/moonlight-arduino", 0.2)
    assert LOG == ["held"]
