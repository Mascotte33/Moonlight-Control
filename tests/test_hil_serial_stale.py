import os
import pty
import select
import threading
import time

import pytest

from mlc.hil import serial_line
from mlc.hil.firmware_smoke import run_firmware_smoke
from mlc.hil.serial_line import SerialLine
from mlc.sim.fake_arduino import FirmwareEmulator


class EmulatedBoard:
    def __init__(self, stale=b"", stale_delay_s=None, noise=False):
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.emu = FirmwareEmulator()
        self.stale = stale
        self.stale_delay_s = stale_delay_s
        self.noise = noise
        self.received = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def queue_stale(self):
        os.write(self.master, self.stale)

    def serve(self):
        if self.stale_delay_s is not None:
            time.sleep(self.stale_delay_s)
            self.queue_stale()
        buf = b""
        while not self.stop.is_set():
            if self.noise and select.select([], [self.master], [], 0)[1]:
                os.write(self.master, b"OK\r\n")
            ready, _, _ = select.select([self.master], [], [], 0.01)
            if not ready:
                continue
            buf += os.read(self.master, 1024)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode().strip("\r")
                self.received.append(line)
                os.write(self.master, (self.emu.process_line(line) + "\r\n").encode())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)
        os.close(self.master)
        os.close(self.slave)


def wait_readable(fd):
    assert select.select([fd], [], [], 2.0)[0], "stale bytes never reached the port"


def replies(transcript):
    return [t["reply"] for t in transcript]


def test_stale_ok_queued_before_first_command_is_discarded():
    with EmulatedBoard(stale=b"OK\r\n") as board, SerialLine(board.path, 2.0) as line:
        board.queue_stale()
        wait_readable(line.fd)
        board.thread.start()
        transcript = run_firmware_smoke(line.exchange)
    assert replies(transcript) == ["OK", "PONG", "ERR", "OK"]
    assert all(t["ok"] for t in transcript)
    assert board.received == ["X", "P", "Q", "X"]


def test_stale_ok_arriving_just_after_open_is_discarded():
    with EmulatedBoard(stale=b"OK\r\n", stale_delay_s=0.05) as board:
        board.thread.start()
        with SerialLine(board.path, 2.0) as line:
            transcript = run_firmware_smoke(line.exchange)
    assert replies(transcript) == ["OK", "PONG", "ERR", "OK"]
    assert board.received == ["X", "P", "Q", "X"]


def test_late_reply_from_a_previous_command_is_not_read_as_the_next_reply():
    with EmulatedBoard(stale=b"PONG\r\n") as board, SerialLine(board.path, 2.0) as line:
        board.thread.start()
        assert line.exchange("X") == "OK"
        board.queue_stale()
        wait_readable(line.fd)
        assert line.exchange("Q") == "ERR"


def test_stale_bytes_are_returned_by_the_discard():
    with EmulatedBoard(stale=b"OK\r\nPONG\r\n") as board, SerialLine(board.path, 2.0) as line:
        board.queue_stale()
        wait_readable(line.fd)
        assert line.discard_stale() == b"OK\r\nPONG\r\n"
        assert line.discard_stale() == b""


def test_wrong_reply_still_fails_and_still_releases():
    with EmulatedBoard() as board, SerialLine(board.path, 2.0) as line:
        board.thread.start()
        transcript = run_firmware_smoke(line.exchange, (("X", "OK"), ("P", "OK"), ("X", "OK")))
    assert transcript[1] == {"sent": "P", "reply": "PONG", "expected": "OK", "ok": False}
    assert transcript[-1]["sent"] == "X" and transcript[-1]["ok"]
    assert board.received == ["X", "P", "X"]


def test_endless_noise_cannot_stop_the_release(monkeypatch):
    monkeypatch.setattr(serial_line, "DRAIN_MAX_S", 0.2)
    with EmulatedBoard(noise=True) as board, SerialLine(board.path, 0.5) as line:
        board.thread.start()
        started = time.monotonic()
        line.exchange("X")
        assert time.monotonic() - started < 2.0
    assert "X" in board.received


@pytest.mark.parametrize("timeout", [float("nan"), float("inf")])
def test_discard_is_bounded_whatever_the_reply_timeout(monkeypatch, timeout):
    monkeypatch.setattr(serial_line, "DRAIN_MAX_S", 0.2)
    with EmulatedBoard(noise=True) as board, SerialLine(board.path, timeout) as line:
        board.thread.start()
        started = time.monotonic()
        line.discard_stale()
        assert time.monotonic() - started < 1.0


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_interrupt_during_the_discard_still_sends_release(interrupt):
    with EmulatedBoard() as board, SerialLine(board.path, 2.0) as line:
        board.thread.start()
        real = line.discard_stale
        calls = []

        def interrupted():
            calls.append(1)
            if len(calls) == 1:
                raise interrupt()
            return real()

        line.discard_stale = interrupted
        with pytest.raises(interrupt):
            run_firmware_smoke(line.exchange)
    assert board.received == ["X"]
