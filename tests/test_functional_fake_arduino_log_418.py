import os
import select
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest

from mlc.hil.serial_line import SerialLine, SerialTimeoutError

SLOW_LAST_LOG_FIRMWARE = """
import sys, time
from pathlib import Path

from mlc.sim.fake_arduino import main

real_open = Path.open
opened = []


def slow_open(self, *args, **kwargs):
    if str(self) == sys.argv[1]:
        opened.append(self)
        if len(opened) == int(sys.argv[2]):
            time.sleep(0.5)
    return real_open(self, *args, **kwargs)


Path.open = slow_open
main(["--log", sys.argv[1]])
"""


@contextmanager
def firmware(*argv):
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        yield proc, proc.stdout.readline().strip()
    finally:
        proc.terminate()
        proc.communicate(timeout=5)


def test_every_reply_of_a_batch_is_logged_before_it_arrives(tmp_path):
    lines = ["D shift+w", "Q", "", "P", "X"]
    expected = ["D shift+w -> OK", "Q -> ERR", " -> ERR", "P -> PONG", "X -> OK"]
    log = tmp_path / "firmware.log"
    with (
        firmware("-c", SLOW_LAST_LOG_FIRMWARE, str(log), str(len(lines))) as (_, tty_path),
        SerialLine(tty_path) as port,
    ):
        os.write(port.fd, "".join(f"{line}\n" for line in lines).encode())
        buf = b""
        seen = 0
        deadline = time.monotonic() + 10
        while seen < len(lines):
            assert time.monotonic() < deadline, buf
            if select.select([port.fd], [], [], 0.1)[0]:
                buf += os.read(port.fd, 1)
            if buf.count(b"\n") > seen:
                seen += 1
                assert log.read_text().splitlines()[:seen] == expected[:seen]
    assert buf.decode().split() == ["OK", "ERR", "ERR", "PONG", "OK"]


def test_a_release_that_cannot_be_logged_is_never_confirmed(tmp_path):
    log = tmp_path / "missing-dir" / "firmware.log"
    with (
        firmware("-m", "mlc.sim.fake_arduino", "--log", str(log)) as (proc, tty_path),
        SerialLine(tty_path, timeout_s=3) as port,
    ):
        with pytest.raises((SerialTimeoutError, OSError)):
            port.exchange("X")
        assert proc.wait(5) != 0
        assert "FileNotFoundError" in proc.stderr.read()
