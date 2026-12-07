import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import zmq
from conformance_bot import short_dir

BIN = Path(sys.executable).parent


@pytest.fixture
def fake_bot():
    procs = []

    def start(*extra: str) -> list[str]:
        d = short_dir()
        args = [
            "--state-endpoint",
            f"ipc://{d}/t",
            "--command-endpoint",
            f"ipc://{d}/c",
            "--state-file",
            str(d / "s.json"),
        ]
        procs.append(
            subprocess.Popen([BIN / "mlc-fake-bot", "--rate", "20", *args, *extra])  # noqa: S603
        )
        time.sleep(0.5)
        return args

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(5)


def bot_state(args: list[str]) -> dict:
    ctx = zmq.Context()
    try:
        req = ctx.socket(zmq.REQ)
        req.setsockopt(zmq.RCVTIMEO, 3000)
        req.connect(args[3])
        req.send_json({"schema_version": 1, "id": "probe", "cmd": "get_snapshot"})
        return req.recv_json()["snapshot"]
    finally:
        ctx.destroy(linger=0)


def check(args: list[str], *extra: str) -> subprocess.Popen:
    return subprocess.Popen(  # noqa: S603
        [BIN / "mlc-contract-check", *args, "--timeout", "2", *extra],
        stdout=subprocess.PIPE,
        text=True,
    )


def test_fake_bot_passes_every_check_and_is_left_paused(fake_bot):
    args = fake_bot("--pc-silent-after", "1")
    proc = check(args, "--pc-silent-after", "1")
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 0, out
    lines = out.splitlines()
    assert all(line.startswith("PASS  ") for line in lines), out
    assert "PASS  dead-man: silent 1 s -> pc_silent and paused" in lines
    assert bot_state(args)["bot"]["state"] == "paused"


def test_fake_bot_pc_silent_after_flag_trips_dead_man(fake_bot):
    args = fake_bot("--pc-silent-after", "0.3")
    ctx = zmq.Context()
    try:
        sub = ctx.socket(zmq.SUB)
        sub.setsockopt(zmq.SUBSCRIBE, b"")
        sub.setsockopt(zmq.RCVTIMEO, 3000)
        sub.connect(args[1])
        deadline = time.time() + 5
        while time.time() < deadline:
            snap = json.loads(sub.recv())
            if "pc_silent" in snap["safety"]["tripped"]:
                break
        assert "pc_silent" in snap["safety"]["tripped"]
        assert snap["bot"]["state"] == "paused"
    finally:
        ctx.destroy(linger=0)


def test_fake_bot_without_dead_man_fails_the_check(fake_bot):
    args = fake_bot()
    proc = check(args, "--pc-silent-after", "0.5")
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 1
    assert "FAIL  dead-man: silent 0.5 s -> pc_silent and paused" in out
    assert bot_state(args)["bot"]["state"] == "paused"


def test_ctrl_c_leaves_fake_bot_paused(fake_bot):
    args = fake_bot("--pc-silent-after", "60")
    proc = check(args, "--pc-silent-after", "60")
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if line.startswith("PASS  resume"):
            break
    assert bot_state(args)["bot"]["state"] == "running"
    proc.send_signal(signal.SIGINT)
    out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 130, "".join(lines) + out
    assert "INTERRUPTED" in out and "PASS  final pause: bot left paused" in out
    assert "Traceback" not in out
    assert bot_state(args)["bot"]["state"] == "paused"
