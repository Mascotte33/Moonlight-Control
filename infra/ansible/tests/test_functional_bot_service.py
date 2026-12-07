import json
import os
import pty
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_bot_service_release import SCRIPT, Firmware, load_release, run_script

ANSIBLE = Path(__file__).resolve().parents[1]


class ScriptedPort:
    def __init__(self, on_line) -> None:
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.on_line = on_line
        self.raw = b""
        self.closed = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not self.closed:
            if not select.select([self.master], [], [], 0.05)[0]:
                continue
            self.raw += os.read(self.master, 1024)
            if b"\n" in self.raw:
                self.on_line(self)
                return

    def close(self) -> None:
        self.closed = True
        self.thread.join()
        for fd in (self.master, self.slave):
            try:
                os.close(fd)
            except OSError:
                pass


def unplug(port: ScriptedPort) -> None:
    os.close(port.master)
    port.master = -1


def answer_in_two_pieces(port: ScriptedPort) -> None:
    os.write(port.master, b"O")
    time.sleep(0.3)
    os.write(port.master, b"K\r\n")


@pytest.fixture
def firmware():
    fw = Firmware()
    yield fw
    fw.close()


@pytest.fixture
def silent_firmware():
    fw = Firmware(answer=False)
    yield fw
    fw.close()


@pytest.fixture
def scripted():
    ports = []

    def make(on_line):
        port = ScriptedPort(on_line)
        ports.append(port)
        return port

    yield make
    for port in ports:
        port.close()


def test_arduino_lost_after_x_exits_non_zero_without_hanging(scripted):
    port = scripted(unplug)
    started = time.monotonic()
    done = run_script(port.path)
    assert port.raw == b"X\n"
    assert done.returncode == 4
    assert "inputs NOT released" in done.stderr
    assert time.monotonic() - started < 5


def test_reply_split_across_reads_still_counts_as_released(scripted):
    port = scripted(answer_in_two_pieces)
    done = run_script(port.path)
    assert done.returncode == 0, done.stderr
    assert port.raw == b"X\n"


def test_stale_reply_left_from_the_bot_is_not_taken_as_the_ack(firmware):
    os.write(firmware.master, b"ERR\r\n")
    time.sleep(0.2)
    done = run_script(firmware.path)
    assert done.returncode == 0, done.stderr
    assert firmware.emulator.release_all_count == 1


def test_port_without_dialout_permission_exits_non_zero_with_message(tmp_path):
    port = tmp_path / "moonlight-arduino"
    port.write_text("")
    port.chmod(0)
    if os.access(port, os.R_OK | os.W_OK):
        pytest.fail("this test must not run as root: root ignores file modes")
    started = time.monotonic()
    done = run_script(str(port))
    assert done.returncode == 2
    assert "Permission denied" in done.stderr
    assert "inputs NOT released" in done.stderr
    assert time.monotonic() - started < 5


def test_udev_symlink_left_dangling_after_unplug_counts_as_missing(tmp_path):
    link = tmp_path / "moonlight-arduino"
    link.symlink_to(tmp_path / "ttyACM0")
    done = run_script(str(link))
    assert done.returncode == 2
    assert "missing; inputs NOT released" in done.stderr


def test_release_follows_the_udev_symlink_to_the_firmware(firmware, tmp_path):
    link = tmp_path / "moonlight-arduino"
    link.symlink_to(firmware.path)
    firmware.emulator.process_line("D w")
    done = run_script(str(link))
    assert done.returncode == 0, done.stderr
    assert not firmware.emulator.anything_held


def test_sigterm_mid_exchange_ends_at_once_after_x_was_written(silent_firmware):
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-I", str(SCRIPT), silent_firmware.path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 2
    while silent_firmware.raw != b"X\n" and time.monotonic() < deadline:
        time.sleep(0.02)
    proc.send_signal(signal.SIGTERM)
    started = time.monotonic()
    proc.wait(timeout=5)
    proc.stdout.close()
    proc.stderr.close()
    assert silent_firmware.raw == b"X\n"
    assert proc.returncode != 0
    assert time.monotonic() - started < 1


def test_deadline_already_past_returns_at_once_and_sends_at_most_one_x(firmware):
    started = time.monotonic()
    code = load_release().release(firmware.path, timeout=0)
    assert time.monotonic() - started < 1
    assert code in (0, 4)
    assert firmware.raw in (b"", b"X\n")


def test_back_to_back_stops_each_release_even_after_a_failed_one(tmp_path, firmware):
    missing = run_script(str(tmp_path / "gone"))
    ok = run_script(firmware.path)
    again = run_script(firmware.path)
    assert missing.returncode == 2
    assert (ok.returncode, again.returncode) == (0, 0)
    assert firmware.emulator.release_all_count == 2


@pytest.mark.parametrize(
    "exec_start", ["", "/opt/moonlight/bot --LIVE", "/opt/moonlight/bot --mode=Live_Mode"]
)
def test_role_refuses_live_or_empty_exec_start_before_any_change(exec_start, tmp_path):
    extra = {
        "target": "localhost",
        "bot_service_user": "nobody",
        "bot_service_exec_start": exec_start,
        "bot_service_unit_dir": str(tmp_path / "unit"),
        "bot_service_release_path": str(tmp_path / "bin" / "release"),
    }
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(Path(sys.executable).with_name("ansible-playbook")),
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            json.dumps(extra),
            "-e",
            '{"ansible_become": false}',
            "bot_service.yml",
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode != 0
    assert "must not mention live mode" in done.stdout
    assert "changed=0" in done.stdout
    assert not (tmp_path / "unit").exists()
    assert not (tmp_path / "bin").exists()
