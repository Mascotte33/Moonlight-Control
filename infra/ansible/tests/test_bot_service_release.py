import ast
import fcntl
import importlib.util
import os
import pty
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from mlc.sim.fake_arduino import FirmwareEmulator

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "roles"
    / "bot_service"
    / "files"
    / "moonlight-release-inputs.py"
)
REPO = Path(__file__).resolve().parents[3]


def load_release():
    spec = importlib.util.spec_from_file_location("moonlight_release_inputs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_script(port: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-I", str(SCRIPT), port], capture_output=True, text=True, timeout=timeout
    )


class Firmware:
    def __init__(self, answer: bool = True) -> None:
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.emulator = FirmwareEmulator()
        self.raw = b""
        self.answer = answer
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        buf = b""
        while not self.stop.is_set():
            if not select.select([self.master], [], [], 0.05)[0]:
                continue
            try:
                data = os.read(self.master, 1024)
            except OSError:
                continue
            self.raw += data
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                reply = self.emulator.process_line(line.decode().strip("\r"))
                if self.answer:
                    os.write(self.master, (reply + "\r\n").encode())

    def close(self) -> None:
        self.stop.set()
        self.thread.join()
        os.close(self.master)
        os.close(self.slave)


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


def test_release_against_mlc_fake_arduino_process():
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", "from mlc.sim.fake_arduino import main; main()"],
        stdout=subprocess.PIPE,
        text=True,
        cwd=REPO,
    )
    try:
        port = proc.stdout.readline().strip()
        done = run_script(port)
    finally:
        proc.kill()
        proc.wait()
    assert done.returncode == 0, done.stderr
    assert "released all inputs" in done.stdout


def test_release_lets_go_of_held_keys_and_buttons(firmware):
    firmware.emulator.process_line("D shift+w")
    firmware.emulator.process_line("H L")
    assert firmware.emulator.anything_held
    done = run_script(firmware.path)
    assert done.returncode == 0, done.stderr
    assert not firmware.emulator.anything_held
    assert firmware.emulator.release_all_count == 1


def test_release_only_ever_sends_x(firmware):
    run_script(firmware.path)
    run_script(firmware.path)
    assert firmware.raw == b"X\n" * 2
    assert firmware.emulator.log[-2:] == ["X", "X"]


def test_script_has_no_way_to_send_anything_but_x():
    tree = ast.parse(SCRIPT.read_text())
    writes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "write"
    ]
    assert len(writes) == 1
    assert load_release().RELEASE_ALL == b"X\n"


def test_script_is_stdlib_only():
    tree = ast.parse(SCRIPT.read_text())
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert imported
    assert imported <= set(sys.stdlib_module_names)
    assert SCRIPT.read_text().startswith("#!/usr/bin/python3 -I\n")


def test_missing_port_exits_non_zero_with_message(tmp_path):
    started = time.monotonic()
    done = run_script(str(tmp_path / "moonlight-arduino"))
    assert done.returncode == 2
    assert "missing; inputs NOT released" in done.stderr
    assert time.monotonic() - started < 5


def test_busy_port_exits_non_zero_without_hanging(firmware):
    holder = os.open(firmware.path, os.O_RDWR | os.O_NOCTTY)
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        started = time.monotonic()
        done = run_script(firmware.path)
    finally:
        os.close(holder)
    assert done.returncode == 3
    assert "busy; inputs NOT released" in done.stderr
    assert time.monotonic() - started < 5
    assert firmware.raw == b""


def test_silent_port_times_out_non_zero(silent_firmware):
    started = time.monotonic()
    done = run_script(silent_firmware.path)
    assert done.returncode == 4
    assert "no reply within 2 s" in done.stderr
    assert time.monotonic() - started < 5


def test_non_serial_path_is_refused(tmp_path):
    plain = tmp_path / "plain"
    plain.write_text("")
    done = run_script(str(plain))
    assert done.returncode == 2
    assert "not a serial port" in done.stderr
    assert plain.read_text() == ""


def test_err_reply_is_a_failure(monkeypatch):
    release = load_release()
    monkeypatch.setattr(release, "open_port", lambda port: os.open(os.devnull, os.O_RDWR))
    monkeypatch.setattr(release.os, "isatty", lambda fd: True)
    monkeypatch.setattr(release, "configure", lambda fd: None)
    monkeypatch.setattr(release, "exchange", lambda fd, deadline: b"ERR")
    assert release.release("/dev/moonlight-arduino") == 4


def test_wrong_argument_count_is_refused():
    assert load_release().main([]) == 2
    assert load_release().main(["a", "b"]) == 2
