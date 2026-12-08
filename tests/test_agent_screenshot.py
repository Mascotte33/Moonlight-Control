import ast
import shutil
import socket
import struct
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mlc.agent import screenshot
from mlc.agent.app import create_app

TOKEN = "s" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ROOT = Path(__file__).resolve().parents[1]
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
INPUT_LIBRARIES = {"pynput", "pyautogui", "xdotool", "evdev", "uinput", "keyboard", "mouse", "Xlib"}


def client(tmp_path, capture=screenshot.capture_screen):
    return TestClient(create_app(tmp_path / "state.json", token=TOKEN, screenshot_capture=capture))


def png_size(data):
    assert data[:8] == PNG_MAGIC
    return struct.unpack(">II", data[16:24])


def x11_env(monkeypatch, display):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    if display is None:
        monkeypatch.delenv("DISPLAY", raising=False)
    else:
        monkeypatch.setenv("DISPLAY", display)


def test_returns_png_from_capture(tmp_path):
    response = client(tmp_path, lambda: PNG_MAGIC + b"rest").get("/screenshot", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == PNG_MAGIC + b"rest"


def test_requires_token(tmp_path):
    calls = []
    response = client(tmp_path, lambda: calls.append(1) or b"x").get("/screenshot")
    assert response.status_code == 401
    assert calls == []


def test_no_display_is_503_and_agent_keeps_running(tmp_path, monkeypatch):
    x11_env(monkeypatch, None)
    app = client(tmp_path)
    response = app.get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "no display (DISPLAY is not set)"}
    assert app.get("/health").status_code == 200


@pytest.mark.parametrize(
    "env",
    [
        {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"},
        {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"},
    ],
)
def test_wayland_session_is_503(tmp_path, monkeypatch, env):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    response = client(tmp_path).get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "wayland session not supported, X11 only"}


def test_unreachable_display_is_503(tmp_path, monkeypatch):
    x11_env(monkeypatch, ":987")
    response = client(tmp_path).get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["detail"].startswith("capture failed: ")


def test_capture_exception_is_503_and_agent_keeps_running(tmp_path):
    def broken():
        raise RuntimeError("XGetImage failed")

    app = client(tmp_path, broken)
    response = app.get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "capture failed: RuntimeError"}
    assert app.get("/health").status_code == 200
    assert app.get("/screenshot", headers=AUTH).status_code == 503


def test_empty_capture_is_503(tmp_path, monkeypatch):
    x11_env(monkeypatch, ":0")

    class Shot:
        rgb = b""
        size = (0, 0)

    class Screen:
        monitors = [{}]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def grab(self, _):
            return Shot()

    import mss
    import mss.tools

    monkeypatch.setattr(mss, "MSS", Screen)
    monkeypatch.setattr(mss.tools, "to_png", lambda *_: b"")
    response = client(tmp_path).get("/screenshot", headers=AUTH)
    assert response.status_code == 503
    assert response.json() == {"detail": "capture returned no image"}


def test_no_input_library_is_a_dependency_or_import():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    names = {d.split(">")[0].split("=")[0].split("<")[0].strip().lower() for d in deps}
    assert "mss" in names
    assert not names & {n.lower() for n in INPUT_LIBRARIES}
    tree = ast.parse((ROOT / "src/mlc/agent/screenshot.py").read_text())
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in (
            node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")]
        )
    }
    assert not imported & INPUT_LIBRARIES


X11_SOCKET_DIR = "/tmp/.X11-unix"  # noqa: S108 - X11 socket path is fixed by the X server


def x_accepts(number):
    for address in (f"\0{X11_SOCKET_DIR}/X{number}", f"{X11_SOCKET_DIR}/X{number}"):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            try:
                sock.connect(address)
            except OSError:
                continue
            return True
    return False


def free_display():
    for number in range(90, 200):
        if not x_accepts(number) and not Path(f"/tmp/.X{number}-lock").exists():  # noqa: S108 - X lock path is fixed by the X server
            return number
    pytest.skip("no free X display number")


@pytest.fixture
def xvfb_display():
    xvfb = shutil.which("Xvfb")
    if xvfb is None or sys.platform != "linux":
        pytest.skip("Xvfb not available")
    number = free_display()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, Xvfb resolved from PATH above
        [xvfb, f":{number}", "-screen", "0", "320x200x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15
    try:
        while not x_accepts(number):
            assert proc.poll() is None, "Xvfb exited before accepting connections"
            assert time.monotonic() < deadline, "Xvfb did not accept connections"
            time.sleep(0.05)
        yield f":{number}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_real_capture_under_xvfb(tmp_path, monkeypatch, xvfb_display):
    x11_env(monkeypatch, xvfb_display)
    response = client(tmp_path).get("/screenshot", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert png_size(response.content) == (320, 200)
