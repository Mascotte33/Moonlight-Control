import os
import threading
import time

import pytest
from command_socket_server import CommandSocketServer, json_reply
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mlc.agent import app as agent_app
from mlc.agent.app import GRACEFUL_SHUTDOWN_S, create_app, serve
from mlc.agent.bot_socket import BotSocket
from mlc.agent.bounded_read import MAX_HUNG_READS, BoundedRead
from mlc.agent.command import COMMAND_THREADS, command_router
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "f" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def snapshot(state="running"):
    snap = FakeBot().step()
    snap["bot"]["state"] = state
    snap["ts"] = time.time()
    return snap


def test_state_and_ws_report_unreadable_when_state_read_hangs(tmp_path):
    os.mkfifo(tmp_path / "state.json")
    app = create_app(tmp_path / "state.json", token=TOKEN, state_read_timeout_s=0.1)
    with TestClient(app) as client:
        started = time.monotonic()
        assert client.get("/state", headers=AUTH).json() == {
            "status": "unreadable",
            "snapshot": None,
        }
        assert time.monotonic() - started < 2
        with client.websocket_connect("/ws/state", headers=AUTH) as ws:
            assert ws.receive_json() == {"status": "unreadable", "snapshot": None}


def test_a_finished_read_is_never_served_again(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, snapshot())
    with TestClient(create_app(path, token=TOKEN)) as client:
        assert client.get("/health").json()["bot"] == "ok"
        path.unlink()
        assert client.get("/health").json()["bot"] == "no_bot"
        path.write_text("{not json")
        assert client.get("/health").json()["bot"] == "invalid"
        write_state_file(path, snapshot("stopped"))
        assert client.get("/state", headers=AUTH).json()["snapshot"]["bot"]["state"] == "stopped"


def test_read_error_reaches_the_caller_and_the_next_read_runs_again():
    calls = []

    def read():
        calls.append(1)
        if len(calls) == 1:
            raise PermissionError("state.json")
        return "fresh"

    bounded = BoundedRead(read, 1.0, "fallback")
    with pytest.raises(PermissionError):
        bounded()
    assert bounded() == "fresh"
    assert len(calls) == 2


def test_replaced_state_file_is_read_again_after_many_hung_reads(tmp_path):
    path = tmp_path / "state.json"
    os.mkfifo(path)
    with TestClient(create_app(path, token=TOKEN, state_read_timeout_s=0.05)) as client:
        statuses = [client.get("/health").json()["bot"] for _ in range(2 * MAX_HUNG_READS)]
        assert statuses == ["unreadable"] * 2 * MAX_HUNG_READS
        write_state_file(path, snapshot())
        assert wait_for(lambda: client.get("/health").json()["bot"] == "ok", 3.0), (
            "agent stays unreadable after the state file came back"
        )


def test_estop_reaches_the_bot_while_the_state_read_hangs(tmp_path, ipc_root):
    path = tmp_path / "state.json"
    os.mkfifo(path)
    endpoint = f"ipc://{ipc_root}/command"
    app = create_app(path, token=TOKEN, command_endpoint=endpoint, state_read_timeout_s=0.05)
    with (
        CommandSocketServer(
            endpoint, lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True})
        ) as bot,
        TestClient(app) as client,
    ):
        assert client.get("/health").json()["bot"] == "unreadable"
        started = time.monotonic()
        response = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
        assert time.monotonic() - started < 2
        metrics = client.get("/metrics", headers=AUTH).text
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert [r["cmd"] for r in bot.received] == ["estop"]
    assert 'mlc_bot_status{status="unreadable"} 1\n' in metrics


class FlakyBot:
    def __init__(self, failures):
        self.failures = failures
        self.sent = []

    def send(self, cmd):
        self.sent.append(cmd)
        if len(self.sent) <= self.failures:
            raise RuntimeError("socket blew up")
        return {"schema_version": 1, "id": "x", "ok": True}


def test_handler_crash_frees_its_thread_and_estop_still_goes_through():
    bot = FlakyBot(2 * COMMAND_THREADS)
    app = FastAPI()
    app.include_router(command_router(bot))
    client = TestClient(app, raise_server_exceptions=False)
    for _ in range(2 * COMMAND_THREADS):
        assert client.post("/command", json={"cmd": "pause"}).status_code == 500
    response = client.post("/command", json={"cmd": "estop"})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert bot.sent[-1] == "estop"


def test_concurrent_estops_each_reach_the_bot(ipc_root):
    endpoint = f"ipc://{ipc_root}/command"
    app = FastAPI()
    app.include_router(command_router(BotSocket(endpoint, 2.0)))
    replies = []
    with (
        CommandSocketServer(
            endpoint, lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True})
        ) as bot,
        TestClient(app) as client,
    ):
        callers = [
            threading.Thread(
                target=lambda: replies.append(client.post("/command", json={"cmd": "estop"}))
            )
            for _ in range(3 * COMMAND_THREADS)
        ]
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(10)
    assert [r.status_code for r in replies] == [200] * 3 * COMMAND_THREADS
    assert [r["cmd"] for r in bot.received] == ["estop"] * 3 * COMMAND_THREADS


def test_serve_caps_graceful_shutdown_and_keeps_the_bind(monkeypatch):
    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))
    app = FastAPI()
    serve(app, "127.0.0.1", 8787)
    assert calls == [((app,), {"host": "127.0.0.1", "port": 8787, "timeout_graceful_shutdown": 3})]
    assert GRACEFUL_SHUTDOWN_S == 3
    assert agent_app.STATE_READ_TIMEOUT_S == 1.0
