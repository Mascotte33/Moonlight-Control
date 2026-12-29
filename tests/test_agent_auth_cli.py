import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
from own_port import closed_port, start_on_own_port

AGENT = [sys.executable, "-c", "from mlc.agent.app import main; main()"]
TOKEN = "cli-" + "q" * 44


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
    with closed_port() as port:
        result = subprocess.run(  # noqa: S603 - fixed argv
            AGENT, env=agent_env(tmp_path, port, token), capture_output=True, text=True, timeout=30
        )
    assert result.returncode != 0
    assert "mlc-agent: MLC_TOKEN" in result.stderr
    assert "Traceback" not in result.stderr
    if token:
        assert token not in result.stderr + result.stdout


def test_running_agent_never_logs_or_returns_the_token(tmp_path):
    log = tmp_path / "agent.log"

    def launch(port):
        with log.open("w") as sink:
            return subprocess.Popen(  # noqa: S603 - fixed argv
                AGENT,
                env=agent_env(tmp_path, port, TOKEN),
                stdout=sink,
                stderr=subprocess.STDOUT,
            )

    proc, port = start_on_own_port(launch, log)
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
        proc.wait(timeout=10)
    output = log.read_text()
    assert no_token[0] == 401 and wrong[0] == 401 and docs[0] == 401
    assert good[0] == 200 and json.loads(good[1])["status"] == "no_bot"
    assert "GET /state" in output
    for _, body in (no_token, wrong, good, docs):
        assert TOKEN not in body
    assert TOKEN not in output
