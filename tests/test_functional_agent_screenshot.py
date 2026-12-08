import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from command_socket_server import CommandSocketServer, json_reply
from fastapi.testclient import TestClient
from test_agent_screenshot import free_display, x11_env, x_accepts

from mlc.agent import screenshot
from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot

TOKEN = "q" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PNG = b"\x89PNG\r\n\x1a\nbody"


def agent(tmp_path, capture, timeout_s=1.0):
    return TestClient(
        create_app(
            tmp_path / "state.json",
            token=TOKEN,
            command_endpoint=f"ipc://{tmp_path}/command",
            command_timeout_s=timeout_s,
            screenshot_capture=capture,
        )
    )


def test_screenshot_sends_nothing_to_the_bot_socket(tmp_path):
    bot = FakeBot()
    with CommandSocketServer(
        f"ipc://{tmp_path}/command", lambda r: json_reply(bot.handle(r))
    ) as server:
        client = agent(tmp_path, lambda: PNG)
        assert client.get("/screenshot", headers=AUTH).status_code == 200
        broken = agent(tmp_path, lambda: (_ for _ in ()).throw(OSError("gone")))
        assert broken.get("/screenshot", headers=AUTH).status_code == 503
    assert server.received == []
    assert bot.state == "running"


def test_capture_error_detail_never_leaks_the_exception_message(tmp_path):
    def leaky():
        raise RuntimeError(f"secret {TOKEN} /home/user/.Xauthority")

    response = agent(tmp_path, leaky).get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "capture failed: RuntimeError"}
    assert TOKEN not in response.text


@pytest.mark.parametrize("session", ["Wayland", "WAYLAND"])
def test_wayland_session_type_is_case_insensitive(tmp_path, monkeypatch, session):
    x11_env(monkeypatch, ":0")
    monkeypatch.setenv("XDG_SESSION_TYPE", session)
    response = agent(tmp_path, screenshot.capture_screen).get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "wayland session not supported, X11 only"}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_estop_still_reaches_the_bot_while_captures_hang(tmp_path):
    bot = FakeBot()
    release = threading.Event()

    def frozen_x_server():
        release.wait(30)
        return PNG

    app = create_app(
        tmp_path / "state.json",
        token=TOKEN,
        command_endpoint=f"ipc://{tmp_path}/command",
        command_timeout_s=1.0,
        screenshot_capture=frozen_x_server,
    )
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    base = f"http://127.0.0.1:{port}"
    with CommandSocketServer(f"ipc://{tmp_path}/command", lambda r: json_reply(bot.handle(r))):
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert time.monotonic() < deadline
                time.sleep(0.05)
            with ThreadPoolExecutor(45) as pool:
                for _ in range(45):
                    pool.submit(httpx.get, f"{base}/screenshot", headers=AUTH, timeout=30)
                time.sleep(1)
                try:
                    response = httpx.post(
                        f"{base}/command", json={"cmd": "estop"}, headers=AUTH, timeout=5
                    )
                except httpx.TimeoutException:
                    response = None
                stopped = bot.state
                release.set()
        finally:
            release.set()
            server.should_exit = True
            thread.join(10)
    assert response is not None, "estop through the agent blocked by hung screenshot captures"
    assert response.status_code == 200
    assert stopped == "stopped"


def test_killed_x_server_is_503_and_agent_keeps_serving(tmp_path, monkeypatch):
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
        x11_env(monkeypatch, f":{number}")
        client = agent(tmp_path, screenshot.capture_screen)
        assert client.get("/screenshot", headers=AUTH).status_code == 200
    finally:
        proc.kill()
        proc.wait(timeout=10)
    response = client.get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["detail"].startswith("capture failed: ")
    assert client.get("/health").status_code == 200
