import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from command_socket_server import CommandSocketServer, json_reply
from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot

TOKEN = "f" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def agent(ipc_root, endpoint=None, timeout_s=1.0):
    app = create_app(
        ipc_root / "state.json",
        token=TOKEN,
        command_endpoint=endpoint or f"ipc://{ipc_root}/command",
        command_timeout_s=timeout_s,
    )
    return TestClient(app)


def test_late_reply_after_timeout_never_answers_the_next_command(ipc_root):
    bot = FakeBot()
    calls = []

    def slow_first(request):
        calls.append(request)
        if len(calls) == 1:
            time.sleep(0.6)
        return json_reply(bot.handle(request))

    with CommandSocketServer(f"ipc://{ipc_root}/command", slow_first):
        client = agent(ipc_root, timeout_s=0.2)
        assert client.post("/command", json={"cmd": "pause"}, headers=AUTH).status_code == 504
        time.sleep(0.6)
        later = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
    assert later.status_code == 200
    assert later.json()["id"] == calls[-1]["id"] != calls[0]["id"]
    assert bot.state == "stopped"


@pytest.mark.parametrize("endpoint", ["not-an-endpoint", "ipc://", "tcp://no-such-host-x:1"])
def test_malformed_endpoint_returns_504_not_500(ipc_root, endpoint):
    response = agent(ipc_root, endpoint=endpoint, timeout_s=0.3).post(
        "/command", json={"cmd": "estop"}, headers=AUTH
    )
    assert response.status_code == 504
    assert "detail" in response.json()


def test_tcp_bot_down_returns_504_within_timeout(ipc_root):
    client = agent(ipc_root, endpoint="tcp://127.0.0.1:1", timeout_s=0.3)
    started = time.monotonic()
    response = client.post("/command", json={"cmd": "stop"}, headers=AUTH)
    assert response.status_code == 504
    assert time.monotonic() - started < 1.5


def test_agent_only_connects_and_never_binds_the_command_socket(ipc_root):
    response = agent(ipc_root, timeout_s=0.2).post("/command", json={"cmd": "pause"}, headers=AUTH)
    assert response.status_code == 504
    assert not (ipc_root / "command").exists()


def test_default_endpoint_is_the_fake_bot_runtime_path(ipc_root, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(ipc_root))
    (ipc_root / "moonlight").mkdir()
    bot = FakeBot()
    endpoint = f"ipc://{ipc_root}/moonlight/command"
    with CommandSocketServer(endpoint, lambda r: json_reply(bot.handle(r))):
        app = create_app(ipc_root / "state.json", token=TOKEN, command_timeout_s=1.0)
        response = TestClient(app).post("/command", json={"cmd": "estop"}, headers=AUTH)
    assert response.status_code == 200 and bot.state == "stopped" and bot.released_all == 1


def test_concurrent_commands_each_get_their_own_reply(ipc_root):
    bot = FakeBot()
    with CommandSocketServer(
        f"ipc://{ipc_root}/command", lambda r: json_reply(bot.handle(r))
    ) as srv:
        client = agent(ipc_root, timeout_s=3.0)
        cmds = ["pause", "resume", "get_snapshot", "reload_config"] * 4 + ["estop"]
        with ThreadPoolExecutor(8) as pool:
            responses = list(
                pool.map(lambda c: client.post("/command", json={"cmd": c}, headers=AUTH), cmds)
            )
    assert [r.status_code for r in responses] == [200] * len(cmds)
    sent_ids = {r["id"] for r in srv.received}
    assert {r.json()["id"] for r in responses} == sent_ids
    assert len(sent_ids) == len(cmds)


def test_bot_gone_mid_request_returns_504_then_recovers(ipc_root):
    bot = FakeBot()
    calls = []

    def dies_first(request):
        calls.append(request)
        if len(calls) == 1:
            return None
        return json_reply(bot.handle(request))

    endpoint = f"ipc://{ipc_root}/command"
    client = agent(ipc_root, timeout_s=0.3)
    with CommandSocketServer(endpoint, dies_first):
        assert client.post("/command", json={"cmd": "pause"}, headers=AUTH).status_code == 504
    with CommandSocketServer(endpoint, dies_first):
        later = client.post("/command", json={"cmd": "stop"}, headers=AUTH)
    assert later.status_code == 200 and bot.state == "stopped" and bot.released_all == 1


def start_fake_bot(ipc_root: Path) -> subprocess.Popen:
    args = [
        sys.executable,
        "-m",
        "mlc.sim.fake_bot",
        "--command-endpoint",
        f"ipc://{ipc_root}/command",
        "--state-endpoint",
        f"ipc://{ipc_root}/telemetry",
        "--state-file",
        str(ipc_root / "state.json"),
        "--rate",
        "20",
    ]
    proc = subprocess.Popen(args, start_new_session=True)  # noqa: S603 - fixed argv, our own module
    deadline = time.monotonic() + 10
    while not (ipc_root / "state.json").exists():
        assert time.monotonic() < deadline, "fake bot did not start"
        time.sleep(0.05)
    return proc


def wait_for_state(path: Path, wanted: str, after: float) -> dict:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            snap = json.loads(path.read_text())
        except (OSError, ValueError):
            snap = {}
        if snap.get("ts", 0) > after and snap.get("bot", {}).get("state") == wanted:
            return snap
        time.sleep(0.05)
    raise AssertionError(f"state never became {wanted}")


def test_real_fake_bot_process_killed_and_restarted(ipc_root):
    client = agent(ipc_root, timeout_s=1.0)
    proc = start_fake_bot(ipc_root)
    try:
        sent = time.time()
        reply = client.post("/command", json={"cmd": "pause"}, headers=AUTH)
        assert reply.status_code == 200 and reply.json()["ok"] is True
        wait_for_state(ipc_root / "state.json", "paused", sent)
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(5)
        assert client.post("/command", json={"cmd": "estop"}, headers=AUTH).status_code == 504
        proc = start_fake_bot(ipc_root)
        sent = time.time()
        reply = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
        assert reply.status_code == 200 and reply.json()["ok"] is True
        snap = wait_for_state(ipc_root / "state.json", "stopped", sent)
        assert snap["bot"]["live_mode"] is False
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(5)
