import json
import os
import pty
import select
import signal
import threading
import time

import pytest

from mlc.hil import serial_line, smoke
from mlc.hil.serial_line import SerialLine
from mlc.hil.sigterm import TerminatedError
from mlc.sim.fake_arduino import FirmwareEmulator

REPORT_KEYS = {"ok", "released", "checks", "firmware"}


class Board:
    def __init__(self, repeat=None):
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.emu = FirmwareEmulator()
        self.repeat = repeat or (lambda line: 1)
        self.received = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def serve(self):
        buf = b""
        while not self.stop.is_set():
            if not select.select([self.master], [], [], 0.01)[0]:
                continue
            buf += os.read(self.master, 1024)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode().strip("\r")
                self.received.append(line)
                reply = (self.emu.process_line(line) + "\r\n").encode()
                os.write(self.master, reply * self.repeat(line))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)
        os.close(self.master)
        os.close(self.slave)


def run_smoke(monkeypatch, tmp_path, board, line_cls=SerialLine, before=None):
    monkeypatch.setattr(
        smoke, "live_mode_off", lambda url: {"check": "live_mode_off", "ok": True, "detail": "x"}
    )
    monkeypatch.setattr(
        smoke, "port_present", lambda port: {"check": "port_present", "ok": True, "detail": "x"}
    )

    def opened(port, timeout):
        line = line_cls(port, timeout)
        if before:
            before(line)
        board.thread.start()
        return line

    monkeypatch.setattr(smoke, "SerialLine", opened)
    with pytest.raises(SystemExit) as exc:
        smoke.main(["--out", str(tmp_path), "--port", board.path, "--skip-session-checks"])
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert REPORT_KEYS <= report.keys()
    return exc.value.code, report


def queue(board, data):
    def put(line):
        os.write(board.master, data)
        assert select.select([line.fd], [], [], 2.0)[0], "stale bytes never reached the port"

    return put


def test_cli_with_stale_ok_on_the_port_passes_and_reports_release(monkeypatch, tmp_path):
    with Board() as board:
        code, report = run_smoke(monkeypatch, tmp_path, board, before=queue(board, b"OK\r\n"))
    assert code == 0
    assert report["ok"] and report["released"]
    assert [t["reply"] for t in report["firmware"]] == ["OK", "PONG", "ERR", "OK"]
    assert board.received == ["X", "P", "Q", "X"]


def test_partial_stale_line_without_newline_is_discarded(monkeypatch, tmp_path):
    with Board() as board:
        code, report = run_smoke(monkeypatch, tmp_path, board, before=queue(board, b"O"))
    assert code == 0
    assert [t["reply"] for t in report["firmware"]] == ["OK", "PONG", "ERR", "OK"]


def test_duplicate_reply_after_every_command_never_shifts_the_next_one(monkeypatch, tmp_path):
    with Board(repeat=lambda line: 2) as board:
        code, report = run_smoke(monkeypatch, tmp_path, board)
    assert code == 0
    assert report["released"]
    assert [t["reply"] for t in report["firmware"]] == ["OK", "PONG", "ERR", "OK"]


def test_late_duplicate_before_the_last_command_does_not_fake_the_release(monkeypatch, tmp_path):
    with Board(repeat=lambda line: 2 if line == "Q" else 1) as board:
        code, report = run_smoke(monkeypatch, tmp_path, board)
    assert code == 0
    assert report["firmware"][-1] == {"sent": "X", "reply": "OK", "expected": "OK", "ok": True}
    assert board.received == ["X", "P", "Q", "X"]


def test_discard_error_mid_run_fails_the_run_and_still_sends_x(monkeypatch, tmp_path):
    class FlakyLine(SerialLine):
        calls = 0

        def discard_stale(self):
            FlakyLine.calls += 1
            if FlakyLine.calls == 2:
                raise OSError(5, "Input/output error")
            return super().discard_stale()

    with Board() as board:
        code, report = run_smoke(monkeypatch, tmp_path, board, line_cls=FlakyLine)
    assert code == 1
    assert not report["ok"]
    assert report["firmware"][1]["reply"].startswith("error:")
    assert report["released"]
    assert board.received == ["X", "X"]


def test_sigterm_during_the_settle_wait_still_sends_x(monkeypatch, tmp_path):
    monkeypatch.setattr(serial_line, "SETTLE_S", 3.0)
    timer = threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM))
    with Board() as board:

        def arm(line):
            os.write(board.master, b"OK\r\n")
            assert select.select([line.fd], [], [], 2.0)[0]
            timer.start()

        started = time.monotonic()
        with pytest.raises(TerminatedError):
            run_smoke(monkeypatch, tmp_path, board, before=arm)
        deadline = time.monotonic() + 2.0
        while board.received != ["X"] and time.monotonic() < deadline:
            time.sleep(0.01)
    timer.cancel()
    assert board.received == ["X"]
    assert time.monotonic() - started < 3.0


@pytest.mark.parametrize("timeout", [0.0, -1.0])
def test_discard_is_bounded_for_zero_and_negative_timeouts(monkeypatch, timeout):
    monkeypatch.setattr(serial_line, "DRAIN_MAX_S", 0.2)
    with Board() as board, SerialLine(board.path, timeout) as line:
        os.write(board.master, b"OK\r\n" * 50)
        assert select.select([line.fd], [], [], 2.0)[0]
        started = time.monotonic()
        assert line.discard_stale().startswith(b"OK\r\n")
        assert time.monotonic() - started < 1.0
