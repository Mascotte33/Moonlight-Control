import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

UV = shutil.which("uv") or "uv"


def state_server(payload):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def arduino():
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        [sys.executable, "-m", "mlc.sim.fake_arduino"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    yield proc.stdout.readline().strip()
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(timeout=5)


def smoke(port, agent, out, live="false"):
    env = {**os.environ, "MLC_LIVE_MODE": live}
    return subprocess.run(  # noqa: S603 - fixed argv
        [
            UV,
            "run",
            "--quiet",
            "mlc-hil-smoke",
            "--port",
            port,
            "--agent",
            agent,
            "--out",
            str(out),
            "--skip-session-checks",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_smoke_passes_against_firmware_emulator(arduino, tmp_path):
    server = state_server({"status": "no_bot", "snapshot": None})
    try:
        result = smoke(arduino, f"http://127.0.0.1:{server.server_port}", tmp_path)
    finally:
        server.shutdown()
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert report["ok"] is True
    assert report["released"] is True
    assert [t["reply"] for t in report["firmware"]] == ["OK", "PONG", "ERR", "OK"]


def test_live_mode_on_never_touches_serial(arduino, tmp_path):
    server = state_server({"status": "ok", "snapshot": {"bot": {"live_mode": True}}})
    try:
        result = smoke(arduino, f"http://127.0.0.1:{server.server_port}", tmp_path)
    finally:
        server.shutdown()
    assert result.returncode == 1
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert report["firmware"] == []
    assert report["ok"] is False


def test_live_mode_env_not_false_fails(arduino, tmp_path):
    result = smoke(arduino, "http://127.0.0.1:1", tmp_path, live="true")
    assert result.returncode == 1
    assert json.loads((tmp_path / "hil-smoke.json").read_text())["firmware"] == []


def test_missing_port_fails_with_evidence(tmp_path):
    server = state_server({"status": "no_bot", "snapshot": None})
    try:
        result = smoke(
            str(tmp_path / "ttyACM9"), f"http://127.0.0.1:{server.server_port}", tmp_path
        )
    finally:
        server.shutdown()
    assert result.returncode == 1
    assert "FAIL arduino_port" in result.stdout


@pytest.mark.parametrize("agent", ["http://0.0.0.0:8787", "http://10.0.0.5:8787"])
def test_non_loopback_agent_is_refused(arduino, tmp_path, agent):
    result = smoke(arduino, agent, tmp_path)
    assert result.returncode != 0
    assert "127.0.0.1" in result.stderr
