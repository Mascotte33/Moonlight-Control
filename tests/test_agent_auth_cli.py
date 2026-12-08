import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

AGENT = [sys.executable, "-c", "from mlc.agent.app import main; main()"]
TOKEN = "cli-" + "q" * 44


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def agent_env(tmp_path, port: int, token: str | None) -> dict:
    env = {**os.environ, "MLC_STATE_FILE": str(tmp_path / "state.json"), "MLC_PORT": str(port)}
    env["MLC_BIND"] = "127.0.0.1"
    env.pop("MLC_TOKEN", None)
    if token is not None:
        env["MLC_TOKEN"] = token
    return env


def status_of(url: str, headers: dict) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - fixed http to 127.0.0.1
    try:
        with urllib.request.urlopen(request, timeout=1) as r:  # noqa: S310 - fixed http to 127.0.0.1
            return r.status, r.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


@pytest.mark.parametrize("token", [None, "", "abc123", "z" * 31])
def test_agent_refuses_to_start_without_a_long_token(tmp_path, token):
    port = free_port()
    result = subprocess.run(  # noqa: S603 - fixed argv
        AGENT, env=agent_env(tmp_path, port, token), capture_output=True, text=True, timeout=30
    )
    assert result.returncode != 0
    assert "mlc-agent: MLC_TOKEN" in result.stderr
    assert "Traceback" not in result.stderr
    if token:
        assert token not in result.stderr + result.stdout


def test_running_agent_never_logs_or_returns_the_token(tmp_path):
    port = free_port()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        AGENT,
        env=agent_env(tmp_path, port, TOKEN),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                if status_of(f"{base}/health", {})[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        no_token = status_of(f"{base}/state", {})
        wrong = status_of(f"{base}/state", {"Authorization": "Bearer " + "w" * 48})
        good = status_of(f"{base}/state", {"Authorization": f"Bearer {TOKEN}"})
        docs = status_of(f"{base}/openapi.json", {})
    finally:
        proc.terminate()
        output, _ = proc.communicate(timeout=10)
    assert no_token[0] == 401 and wrong[0] == 401 and docs[0] == 401
    assert good[0] == 200 and json.loads(good[1])["status"] == "no_bot"
    assert "GET /state" in output
    for _, body in (no_token, wrong, good, docs):
        assert TOKEN not in body
    assert TOKEN not in output
