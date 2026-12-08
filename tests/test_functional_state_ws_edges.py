import ast
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "ft-ws-" + "q" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SRC = Path(__file__).resolve().parents[1] / "src" / "mlc" / "agent" / "state_ws.py"


@pytest.fixture
def state_path(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    return path


@pytest.fixture
def client(state_path):
    return TestClient(create_app(state_path, token=TOKEN, stream_interval_s=0.01))


def test_token_in_query_string_is_refused(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/state?token={TOKEN}") as ws:
            ws.receive_json()
    assert exc.value.code == 1008


def test_schema_invalid_json_is_pushed_as_invalid(client, state_path):
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        assert ws.receive_json()["status"] == "ok"
        state_path.write_text(json.dumps({"schema_version": 1, "ts": time.time()}))
        assert ws.receive_json() == {"status": "invalid", "snapshot": None}
        assert client.get("/state", headers=AUTH).json() == {"status": "invalid", "snapshot": None}


def test_bot_gone_keeps_old_snapshot_but_marks_it_stale(state_path):
    snap = FakeBot().step(now=time.time() - 4.5)
    write_state_file(state_path, snap)
    client = TestClient(create_app(state_path, token=TOKEN, stream_interval_s=0.01))
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        first = ws.receive_json()
        second = ws.receive_json()
    assert first == {"status": "ok", "snapshot": snap}
    assert second == {"status": "stale", "snapshot": snap}
    assert second["snapshot"]["ts"] == snap["ts"]


def test_client_text_frames_do_not_break_the_stream(client, state_path):
    bot = FakeBot()
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        ws.receive_json()
        ws.send_text("hello")
        ws.send_bytes(b"\x00\x01")
        fresh = bot.step()
        write_state_file(state_path, fresh)
        assert ws.receive_json() == {"status": "ok", "snapshot": fresh}


def test_connection_churn_leaves_agent_serving(client):
    for _ in range(40):
        with client.websocket_connect("/ws/state", headers=AUTH) as ws:
            ws.receive_json()
    assert client.get("/state", headers=AUTH).json()["status"] == "ok"
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        assert ws.receive_json()["status"] == "ok"


def test_stream_never_reaches_the_bot_command_path():
    tree = ast.parse(SRC.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    banned = {"zmq", "serial", "mlc.agent.bot_socket", "mlc.agent.command"}
    assert not imported & banned
    assert "live_mode" not in SRC.read_text()


def test_stream_does_not_write_the_state_file(client, state_path):
    before = state_path.stat().st_mtime_ns, state_path.read_bytes()
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        ws.receive_json()
        time.sleep(0.1)
    assert (state_path.stat().st_mtime_ns, state_path.read_bytes()) == before
