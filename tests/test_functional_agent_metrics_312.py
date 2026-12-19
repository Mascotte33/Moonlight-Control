import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_agent_metrics import AUTH, TOKEN, one_hot, parse_exposition, scrape

import mlc.agent.app as agent_app
from mlc.agent.app import create_app
from mlc.agent.bounded_read import MAX_HUNG_READS
from mlc.agent.metrics import STATUSES, render
from mlc.sim.fake_bot import FakeBot, write_state_file

REPO = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((REPO / "contract/state.v1.schema.json").read_text())
RULES = SCHEMA["properties"]["safety"]["properties"]["tripped"]["items"]["enum"]
BOT_STATES = SCHEMA["properties"]["bot"]["properties"]["state"]["enum"]


def app_for(path, **kwargs) -> TestClient:
    return TestClient(create_app(path, token=TOKEN, **kwargs))


def write(path, **changes) -> dict:
    snap = FakeBot().step()
    snap["bot"].update(changes.pop("bot", {}))
    snap["safety"].update(changes.pop("safety", {}))
    write_state_file(path, snap)
    return snap


def scrape_until(client, predicate, deadline_s=3.0) -> dict:
    end = time.monotonic() + deadline_s
    while True:
        metrics = scrape(client)
        if predicate(metrics) or time.monotonic() > end:
            return metrics
        time.sleep(0.05)


def status_of(metrics) -> str:
    return next(labels[0][1] for labels, v in metrics["mlc_bot_status"].items() if v == 1)


@pytest.mark.parametrize("state", BOT_STATES)
def test_every_contract_state_is_one_hot_over_http(tmp_path, state):
    path = tmp_path / "state.json"
    write(path, bot={"state": state})
    metrics = scrape(app_for(path))
    one_hot(metrics["mlc_bot_state"], "state", state, BOT_STATES)


def test_every_contract_safety_rule_tripped_at_once_gives_one_series_each(tmp_path):
    path = tmp_path / "state.json"
    write(path, bot={"state": "paused"}, safety={"tripped": list(RULES)})
    metrics = scrape(app_for(path))
    assert metrics["mlc_safety_tripped"] == {(("name", r),): 1.0 for r in RULES}


def test_status_follows_the_state_file_across_scrapes(tmp_path):
    path = tmp_path / "state.json"
    client = app_for(path)
    write(path)
    assert status_of(scrape_until(client, lambda m: status_of(m) == "ok")) == "ok"
    path.unlink()
    metrics = scrape_until(client, lambda m: status_of(m) == "no_bot")
    one_hot(metrics["mlc_bot_status"], "status", "no_bot", STATUSES)
    assert metrics["mlc_bot_state"] == {} and metrics["mlc_live_mode"] == {}
    path.write_text('{"schema_version": 1, "seq": ')
    metrics = scrape_until(client, lambda m: status_of(m) == "invalid")
    one_hot(metrics["mlc_bot_status"], "status", "invalid", STATUSES)
    assert metrics["mlc_state_age_seconds"] == {}
    write(path, safety={"tripped": ["stuck"]})
    metrics = scrape_until(client, lambda m: status_of(m) == "ok")
    one_hot(metrics["mlc_bot_status"], "status", "ok", STATUSES)
    assert metrics["mlc_safety_tripped"] == {(("name", "stuck"),): 1.0}


def test_future_ts_gives_zero_age_and_ok(tmp_path):
    path = tmp_path / "state.json"
    snap = FakeBot().step(now=time.time() + 3600)
    write_state_file(path, snap)
    metrics = scrape(app_for(path))
    one_hot(metrics["mlc_bot_status"], "status", "ok", STATUSES)
    assert metrics["mlc_state_age_seconds"] == {(): 0.0}


def test_live_mode_false_and_true_render_as_zero_and_one():
    snap = FakeBot().step()
    assert snap["bot"]["live_mode"] is False
    off = parse_exposition(render(snap, "ok", snap["ts"]))
    assert off["mlc_live_mode"]["samples"] == {(): 0.0}
    on = dict(snap, bot=dict(snap["bot"], live_mode=True))
    assert parse_exposition(render(on, "stale", on["ts"] + 10))["mlc_live_mode"]["samples"] == {
        (): 1.0
    }
    assert snap["bot"]["live_mode"] is False


def test_metrics_reads_a_replaced_file_while_earlier_readers_stay_hung(tmp_path):
    path = tmp_path / "state.json"
    os.mkfifo(path)
    client = app_for(path, state_read_timeout_s=0.1)
    for _ in range(MAX_HUNG_READS + 2):
        one_hot(scrape(client)["mlc_bot_status"], "status", "unreadable", STATUSES)
    path.unlink()
    write(path)
    metrics = scrape_until(client, lambda m: status_of(m) == "ok", deadline_s=5.0)
    one_hot(metrics["mlc_bot_status"], "status", "ok", STATUSES)


def test_concurrent_scrapes_while_the_bot_rewrites_state_all_parse(tmp_path):
    path = tmp_path / "state.json"
    write(path)
    client = app_for(path)
    stop = threading.Event()

    def writer():
        bot = FakeBot()
        while not stop.is_set():
            write_state_file(path, bot.step())

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: scrape(client), range(60)))
    finally:
        stop.set()
        thread.join(2)
    assert all(status_of(m) == "ok" for m in results)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": f"Bearer {TOKEN[:-1]}"},
        {"authorization": f"bearer{TOKEN}"},
    ],
)
def test_metrics_refuses_wrong_credentials_without_reading_state(tmp_path, headers):
    path = tmp_path / "state.json"
    write(path, safety={"tripped": ["hp_critical"]})
    client = app_for(path)
    reply = client.get("/metrics", headers=headers)
    assert reply.status_code == 401
    assert "mlc_" not in reply.text
    assert client.get(f"/metrics?token={TOKEN}").status_code == 401


def test_metrics_is_read_only(tmp_path):
    path = tmp_path / "state.json"
    write(path)
    client = app_for(path)
    for method in ("post", "put", "delete"):
        assert getattr(client, method)("/metrics", headers=AUTH).status_code == 405


def test_metrics_failure_paths_never_send_a_command(tmp_path, monkeypatch):
    sent = []

    class RecordingSocket:
        def __init__(self, *args, **kwargs):
            pass

        def send(self, cmd):
            sent.append(cmd)
            return {"ok": True}

    monkeypatch.setattr(agent_app, "BotSocket", RecordingSocket)
    path = tmp_path / "state.json"
    client = app_for(path, state_read_timeout_s=0.1)
    scrape(client)
    path.write_text("{")
    scrape(client)
    path.unlink()
    write(path, bot={"state": "error"}, safety={"tripped": ["arduino_disconnected"]})
    scrape(client)
    path.unlink()
    os.mkfifo(path)
    scrape(client)
    assert sent == []
