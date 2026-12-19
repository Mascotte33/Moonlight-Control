import errno
import importlib.util
import os
import select
import signal
import subprocess
import termios
import threading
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


@pytest.fixture(scope="module")
def flasher():
    spec = importlib.util.spec_from_file_location("moonlight_firmware_flash", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_until(master: int, wanted: bytes, timeout: float = 5) -> bytes:
    seen = b""
    deadline = time.monotonic() + timeout
    while wanted not in seen:
        left = deadline - time.monotonic()
        assert left > 0, f"never saw {wanted!r}, got {seen!r}"
        if select.select([master], [], [], min(left, 0.05))[0]:
            try:
                seen += os.read(master, 64)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                time.sleep(0.02)
    return seen


def start(bench, *extra, **env):
    return subprocess.Popen(  # noqa: S603 - test argv
        bench.argv(*extra),
        env={**bench.env, **env},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_while_waiting_for_ok_to_x_never_touches_or_flashes(bench, sig):
    bench.port.unlink()
    bench.port.symlink_to(bench.silent)
    proc = start(bench, "--reply-timeout", "5")
    assert read_until(bench.silent_master, b"X\n") == b"X\n"
    proc.send_signal(sig)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert termios.tcgetattr(bench.silent_master)[5] != termios.B1200
    assert not (bench.boot_dir / "ttyACM9").exists()
    assert bench.avrdude_calls() == []
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_while_waiting_for_pong_leaves_bot_stopped(bench, sig):
    proc = start(bench, "--return-timeout", "8", STUB_AVRDUDE="silent")
    seen = read_until(bench.silent_master, b"P\n")
    assert set(seen.split()) == {b"P"}
    proc.send_signal(sig)
    _, err = proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert "started" not in err
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    assert bench.firmware() == ["X -> OK"]


def test_retry_after_a_failed_flash_succeeds_and_starts_the_bot(bench):
    first = bench.run(STUB_AVRDUDE="fail")
    assert first.returncode == 6
    assert "firmware NOT verified" in first.stderr
    (bench.boot_dir / "ttyACM9").unlink()
    second = bench.run()
    assert second.returncode == 0, second.stderr
    assert bench.systemctl_verbs() == [
        "is-active",
        "stop",
        "is-active",
        "is-active",
        "stop",
        "is-active",
        "start",
    ]
    assert bench.firmware() == ["X -> OK", "X -> OK", "P -> PONG"]
    assert len(bench.avrdude_calls()) == 2


def test_only_x_and_p_ever_reach_the_board(bench):
    assert bench.run().returncode == 0
    assert [line.split(" -> ")[0] for line in bench.firmware()] == ["X", "P"]
    source = SCRIPT.read_text()
    assert "socket" not in source
    assert "bind" not in source


def test_bootloader_reusing_the_vanished_name_is_found(flasher, tmp_path):
    acm0 = tmp_path / "ttyACM0"
    acm0.touch()
    before = {str(acm0)}

    def reenumerate():
        time.sleep(0.2)
        acm0.unlink()
        time.sleep(0.2)
        acm0.touch()

    worker = threading.Thread(target=reenumerate)
    worker.start()
    found = flasher.find_bootloader(str(tmp_path / "ttyACM*"), before, 3)
    worker.join()
    assert found == str(acm0)


def test_a_port_that_was_already_there_is_never_taken_for_the_bootloader(flasher, tmp_path):
    other = tmp_path / "ttyACM1"
    other.touch()
    started = time.monotonic()
    assert flasher.find_bootloader(str(tmp_path / "ttyACM*"), {str(other)}, 0.5) is None
    assert time.monotonic() - started < 2
