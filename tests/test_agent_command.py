import time

import pytest
from command_socket_server import CommandSocketServer, json_reply
from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot

TOKEN = "c" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def agent(tmp_path, timeout_s=2.0):
    app = create_app(
        tmp_path / "state.json",
        token=TOKEN,
        command_endpoint=f"ipc://{tmp_path}/command",
        command_timeout_s=timeout_s,
    )
    return TestClient(app)


def fake_bot_server(tmp_path, bot):
    return CommandSocketServer(f"ipc://{tmp_path}/command", lambda r: json_reply(bot.handle(r)))


@pytest.mark.parametrize("cmd", ["pause", "stop", "estop"])
def test_stop_paths_leave_bot_not_running_and_release_inputs(tmp_path, cmd):
    bot = FakeBot()
    with fake_bot_server(tmp_path, bot) as server:
        response = agent(tmp_path).post("/command", json={"cmd": cmd}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert bot.state != "running"
    assert bot.released_all == 1
    assert [r["cmd"] for r in server.received] == [cmd]


def test_resume_after_pause_runs_again(tmp_path):
    bot = FakeBot()
    with fake_bot_server(tmp_path, bot):
        client = agent(tmp_path)
        client.post("/command", json={"cmd": "pause"}, headers=AUTH)
        reply = client.post("/command", json={"cmd": "resume"}, headers=AUTH).json()
    assert reply["ok"] is True and bot.state == "running"


def test_refused_command_returns_bot_reply(tmp_path):
    bot = FakeBot(scenario="black_frame")
    bot.step()
    with fake_bot_server(tmp_path, bot):
        response = agent(tmp_path).post("/command", json={"cmd": "resume"}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is False and response.json()["error"] == "safety rule active"


def test_get_snapshot_returns_state(tmp_path):
    with fake_bot_server(tmp_path, FakeBot()):
        reply = agent(tmp_path).post("/command", json={"cmd": "get_snapshot"}, headers=AUTH).json()
    assert reply["ok"] is True and reply["snapshot"]["schema_version"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {"cmd": "heartbeat"},
        {"cmd": "jump"},
        {"cmd": "PAUSE"},
        {"cmd": ["pause"]},
        {"cmd": None},
        {},
        {"cmd": "pause", "id": "x"},
        {"cmd": "pause", "schema_version": 1},
        {"cmd": "pause", "args": {"live_mode": True}},
        {"cmd": "pause", "live_mode": True},
        ["pause"],
        "pause",
    ],
)
def test_rejected_before_socket(tmp_path, body):
    bot = FakeBot()
    with fake_bot_server(tmp_path, bot) as server:
        response = agent(tmp_path).post("/command", json=body, headers=AUTH)
    assert response.status_code == 422
    assert server.received == []
    assert bot.state == "running" and bot.live_mode is False


def test_non_json_body_rejected_before_socket(tmp_path):
    with fake_bot_server(tmp_path, FakeBot()) as server:
        response = agent(tmp_path).post(
            "/command", content=b"pause", headers={**AUTH, "Content-Type": "application/json"}
        )
    assert response.status_code == 422
    assert server.received == []


def test_unauthenticated_command_never_reaches_socket(tmp_path):
    bot = FakeBot()
    with fake_bot_server(tmp_path, bot) as server:
        response = agent(tmp_path).post("/command", json={"cmd": "estop"})
    assert response.status_code == 401
    assert server.received == [] and bot.state == "running"


def test_agent_sends_nothing_on_its_own(tmp_path):
    with fake_bot_server(tmp_path, FakeBot()) as server, agent(tmp_path) as client:
        client.get("/health")
        client.get("/state", headers=AUTH)
        time.sleep(0.5)
    assert server.received == []


def test_no_bot_returns_504_then_later_command_works(tmp_path):
    client = agent(tmp_path, timeout_s=0.3)
    started = time.monotonic()
    response = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
    assert response.status_code == 504
    assert time.monotonic() - started < 2
    bot = FakeBot()
    with fake_bot_server(tmp_path, bot):
        later = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
    assert later.status_code == 200 and bot.state == "stopped"


def test_silent_bot_returns_504_and_socket_is_not_stuck(tmp_path):
    bot = FakeBot()
    calls = []

    def first_silent(request):
        calls.append(request)
        return None if len(calls) == 1 else json_reply(bot.handle(request))

    with CommandSocketServer(f"ipc://{tmp_path}/command", first_silent):
        client = agent(tmp_path, timeout_s=0.3)
        assert client.post("/command", json={"cmd": "pause"}, headers=AUTH).status_code == 504
        later = client.post("/command", json={"cmd": "stop"}, headers=AUTH)
    assert later.status_code == 200 and bot.state == "stopped" and bot.released_all == 1


@pytest.mark.parametrize(
    "make_reply",
    [
        lambda r: b"not json",
        lambda r: json_reply({"schema_version": 1, "id": "someone-else", "ok": True}),
        lambda r: json_reply({"schema_version": 2, "id": r["id"], "ok": True}),
        lambda r: json_reply({"schema_version": 1, "id": r["id"]}),
        lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True, "extra": 1}),
        lambda r: json_reply([1, 2]),
    ],
)
def test_invalid_or_mismatched_reply_returns_502_then_later_command_works(tmp_path, make_reply):
    bot = FakeBot()
    calls = []

    def first_bad(request):
        calls.append(request)
        return make_reply(request) if len(calls) == 1 else json_reply(bot.handle(request))

    with CommandSocketServer(f"ipc://{tmp_path}/command", first_bad):
        client = agent(tmp_path, timeout_s=1.0)
        assert client.post("/command", json={"cmd": "pause"}, headers=AUTH).status_code == 502
        later = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
    assert later.status_code == 200 and bot.state == "stopped"


def test_requests_follow_command_v1(tmp_path):
    with fake_bot_server(tmp_path, FakeBot()) as server:
        client = agent(tmp_path)
        client.post("/command", json={"cmd": "pause"}, headers=AUTH)
        client.post("/command", json={"cmd": "resume"}, headers=AUTH)
    first, second = server.received
    assert set(first) == {"schema_version", "id", "cmd"} and first["schema_version"] == 1
    assert first["id"] != second["id"]
