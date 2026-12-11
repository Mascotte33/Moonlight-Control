import importlib.util
import os
import pty
import shutil
import termios
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "infra"
    / "ansible"
    / "roles"
    / "firmware_flash"
    / "files"
    / "moonlight-firmware-flash.py"
)


def flash_module(tmp_path: Path):
    copy = tmp_path / "moonlight_firmware_flash.py"
    shutil.copy(SCRIPT, copy)
    spec = importlib.util.spec_from_file_location("moonlight_firmware_flash", copy)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_port_that_errors_in_termios_after_the_flash_is_not_verified(tmp_path, monkeypatch, capsys):
    module = flash_module(tmp_path)
    master, slave = pty.openpty()
    port = tmp_path / "moonlight-arduino"
    port.symlink_to(Path("/proc/self/fd") / str(slave))

    def reenumerating(fd, when=termios.TCSAFLUSH):
        raise termios.error(5, "Input/output error")

    monkeypatch.setattr(module.tty, "setraw", reenumerating)
    try:
        rc = module.wait_for_pong(str(port), 0.3)
    finally:
        os.close(master)
        os.close(slave)
    assert rc == module.NO_PONG
    assert "firmware NOT verified" in capsys.readouterr().err


def test_port_that_recovers_from_a_termios_error_still_reaches_pong(tmp_path, monkeypatch):
    module = flash_module(tmp_path)
    port = tmp_path / "moonlight-arduino"
    port.write_text("")
    calls = []

    def flaky_ping(path):
        calls.append(path)
        if len(calls) == 1:
            raise termios.error(5, "Input/output error")
        return b"PONG"

    monkeypatch.setattr(module, "ping", flaky_ping)
    assert module.wait_for_pong(str(port), 2.0) == 0
    assert len(calls) == 2


def test_port_failing_mid_exchange_is_not_verified_with_the_error(tmp_path, monkeypatch, capsys):
    module = flash_module(tmp_path)
    master, slave = pty.openpty()
    port = tmp_path / "moonlight-arduino"
    port.symlink_to(Path("/proc/self/fd") / str(slave))

    def gone(fd, queue):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(module.termios, "tcflush", gone)
    try:
        rc = module.wait_for_pong(str(port), 0.3)
    finally:
        os.close(master)
        os.close(slave)
    assert rc == module.NO_PONG
    err = capsys.readouterr().err
    assert "firmware NOT verified" in err
    assert "Input/output error" in err


def test_port_that_vanishes_after_appearing_keeps_polling_until_pong(tmp_path, monkeypatch):
    module = flash_module(tmp_path)
    port = tmp_path / "moonlight-arduino"
    port.write_text("")
    calls = []

    def reappearing(path):
        calls.append(path)
        if len(calls) == 1:
            raise FileNotFoundError(2, "No such file or directory")
        if len(calls) == 2:
            raise termios.error(25, "Inappropriate ioctl for device")
        return b"PONG"

    monkeypatch.setattr(module, "ping", reappearing)
    assert module.wait_for_pong(str(port), 2.0) == 0
    assert len(calls) == 3
