import os
import time

from command_socket_server import CommandSocketServer, json_reply
from fastapi.testclient import TestClient

from mlc.agent.alerts import AlertTracker, conditions
from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "e" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ALERT_TOKEN = "216:FT-alert-token"  # noqa: S105 - fake token, never sent anywhere
UNREADABLE = "Moonlight needs attention: agent status unreadable"


def snapshot(state="running", tripped=()):
    snap = FakeBot().step()
    snap["bot"]["state"] = state
    snap["safety"]["tripped"] = list(tripped)
    snap["ts"] = time.time()
    return snap


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_unreadable_flapping_is_held_by_cooldown_then_alerts_again():
    now = [0.0]
    tracker = AlertTracker(cooldown_s=60.0, clock=lambda: now[0])
    assert tracker.observe(None, "unreadable") == UNREADABLE
    now[0] = 10.0
    assert tracker.observe(snapshot(), "ok") is None
    now[0] = 20.0
    assert tracker.observe(None, "unreadable") is None
    now[0] = 30.0
    assert tracker.observe(snapshot(), "ok") is None
    now[0] = 81.0
    assert tracker.observe(None, "unreadable") == UNREADABLE


def test_unreadable_turning_into_another_blind_status_alerts_the_new_one():
    tracker = AlertTracker(clock=lambda: 0.0)
    assert tracker.observe(None, "unreadable") == UNREADABLE
    assert tracker.observe(None, "no_bot") == "Moonlight needs attention: agent status no_bot"
    assert tracker.observe(None, "unreadable") is None
    assert tracker.observe(None, "invalid") == "Moonlight needs attention: agent status invalid"


def test_unreadable_keeps_a_bot_error_seen_before_the_spell():
    previous = conditions(snapshot("error", ["stuck"]), "ok")
    assert conditions(None, "unreadable", previous) == {
        "status:unreadable",
        "bot:error",
        "safety:stuck",
    }
    tracker = AlertTracker(clock=lambda: 0.0)
    tracker.observe(snapshot("error", ["stuck"]), "ok")
    assert tracker.observe(None, "unreadable") == UNREADABLE
    assert tracker.observe(snapshot("error", ["stuck"]), "ok") is None


def test_hang_alerts_once_then_recovery_reports_the_stopped_bot(tmp_path):
    path = tmp_path / "state.json"
    os.mkfifo(path)
    sent = []
    app = create_app(
        path,
        (sent.append, ALERT_TOKEN),
        alert_interval_s=0.02,
        token=TOKEN,
        state_read_timeout_s=0.05,
    )
    with TestClient(app) as client:
        assert wait_for(lambda: sent, 5.0), "no alert while the state read hangs"
        assert wait_for(lambda: client.get("/health").json()["bot"] == "unreadable", 3.0)
        path.unlink()
        write_state_file(path, snapshot("stopped"))
        assert wait_for(lambda: client.get("/health").json()["bot"] == "ok", 5.0)
        assert wait_for(lambda: len(sent) == 2, 5.0), "no alert after the state came back"
    assert sent == [UNREADABLE, "Moonlight needs attention: bot state stopped"]
    assert all(ALERT_TOKEN not in text for text in sent)


def test_estop_reaches_the_bot_while_the_unreadable_alert_fires(tmp_path, ipc_root):
    path = tmp_path / "state.json"
    os.mkfifo(path)
    endpoint = f"ipc://{ipc_root}/command"
    sent = []
    app = create_app(
        path,
        (sent.append, ALERT_TOKEN),
        alert_interval_s=0.02,
        token=TOKEN,
        command_endpoint=endpoint,
        state_read_timeout_s=0.05,
    )
    with (
        CommandSocketServer(
            endpoint, lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True})
        ) as bot,
        TestClient(app) as client,
    ):
        assert wait_for(lambda: sent, 5.0)
        started = time.monotonic()
        response = client.post("/command", json={"cmd": "estop"}, headers=AUTH)
        assert time.monotonic() - started < 2
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert [r["cmd"] for r in bot.received] == ["estop"]
    assert sent == [UNREADABLE]
