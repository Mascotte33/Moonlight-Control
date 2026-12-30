import os
import shutil
import signal
import subprocess
import sys
import threading
import time

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from own_port import start_on_own_port
from test_agent_screenshot import free_display, x11_env, x_accepts
from test_functional_agent_screenshot import TOKEN

from mlc.agent import screenshot

AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def frozen_xvfb():
    xvfb = shutil.which("Xvfb")
    if xvfb is None or sys.platform != "linux":
        pytest.skip("Xvfb not available")
    number = free_display()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, Xvfb resolved from PATH above
        [xvfb, f":{number}", "-screen", "0", "160x120x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15
        while not x_accepts(number):
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        yield number, proc
    finally:
        proc.send_signal(signal.SIGCONT)
        proc.kill()
        proc.wait(timeout=10)


def test_sigstopped_x_server_times_out_then_busy_then_recovers(frozen_xvfb, monkeypatch):
    number, proc = frozen_xvfb
    x11_env(monkeypatch, f":{number}")
    app = FastAPI()
    app.include_router(screenshot.screenshot_router(screenshot.capture_screen, 0.5))
    client = TestClient(app)
    assert client.get("/screenshot").status_code == 200
    proc.send_signal(signal.SIGSTOP)
    started = time.monotonic()
    response = client.get("/screenshot")
    assert time.monotonic() - started < 5
    assert response.json() == {"detail": "capture timed out"}
    started = time.monotonic()
    assert client.get("/screenshot").json() == {"detail": "capture busy"}
    assert time.monotonic() - started < 0.5
    proc.send_signal(signal.SIGCONT)
    deadline = time.monotonic() + 10
    while (response := client.get("/screenshot")).status_code != 200:
        assert time.monotonic() < deadline, response.text
        time.sleep(0.1)
    assert response.content.startswith(b"\x89PNG")


def test_sigterm_exits_agent_while_capture_hangs_on_frozen_x(frozen_xvfb, tmp_path):
    number, proc = frozen_xvfb
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "MLC_ALERT_WEBHOOK")}
    env |= {
        "DISPLAY": f":{number}",
        "XDG_SESSION_TYPE": "x11",
        "MLC_TOKEN": TOKEN,
        "MLC_BIND": "127.0.0.1",
        "MLC_STATE_FILE": str(tmp_path / "state.json"),
    }
    log = tmp_path / "agent.log"

    def launch(port):
        with log.open("w") as sink:
            return subprocess.Popen(  # noqa: S603 - runs this interpreter's mlc-agent entry point
                [sys.executable, "-c", "from mlc.agent.app import main; main()"],
                env=env | {"MLC_PORT": str(port)},
                stdout=subprocess.DEVNULL,
                stderr=sink,
            )

    agent, port = start_on_own_port(launch, log)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 15
        while True:
            assert agent.poll() is None, log.read_text()
            try:
                if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline
            time.sleep(0.1)
        proc.send_signal(signal.SIGSTOP)
        threading.Thread(
            target=lambda: httpx.get(f"{base}/screenshot", headers=AUTH, timeout=30),
            daemon=True,
        ).start()
        time.sleep(1)
        assert httpx.get(f"{base}/screenshot", headers=AUTH, timeout=2).json() == {
            "detail": "capture busy"
        }
        stopped_at = time.monotonic()
        agent.send_signal(signal.SIGTERM)
        agent.wait(timeout=20)
        elapsed = time.monotonic() - stopped_at
    finally:
        if agent.poll() is None:
            agent.kill()
            agent.wait(timeout=10)
            pytest.fail("mlc-agent did not exit on SIGTERM while a capture hung")
    assert agent.returncode in (0, -signal.SIGTERM)
    assert "Finished server process" in log.read_text()
    assert elapsed < screenshot.CAPTURE_TIMEOUT_S + 5
