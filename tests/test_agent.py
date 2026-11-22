import json
import time

from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file


def test_no_bot(tmp_path):
    client = TestClient(create_app(tmp_path / "state.json"))
    assert client.get("/health").json() == {"agent": "ok", "bot": "no_bot"}


def test_fresh_state(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    body = TestClient(create_app(path)).get("/state").json()
    assert body["status"] == "ok" and body["snapshot"]["seq"] == 1


def test_stale_state(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step(now=time.time() - 60))
    assert TestClient(create_app(path)).get("/health").json()["bot"] == "stale"


def test_invalid_state(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"schema_version": 1}))
    assert TestClient(create_app(path)).get("/health").json()["bot"] == "invalid"
