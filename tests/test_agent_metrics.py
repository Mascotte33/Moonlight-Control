import json
import math
import os
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mlc.agent.app as agent_app
from mlc.agent.app import create_app
from mlc.agent.metrics import BOT_STATES, STATUSES, render
from mlc.sim.fake_bot import FakeBot, write_state_file

REPO = Path(__file__).resolve().parents[1]
TOKEN = "m" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FAMILIES = {
    "mlc_bot_status",
    "mlc_bot_state",
    "mlc_safety_tripped",
    "mlc_live_mode",
    "mlc_state_age_seconds",
}
NAME = r"[a-zA-Z_:][a-zA-Z0-9_:]*"
LABEL = r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\\n]|\\[\\"n])*)"'
SAMPLE = re.compile(rf"^({NAME})(?:\{{({LABEL}(?:,{LABEL})*)?\}})? (\S+)$")
HELP = re.compile(rf"^# HELP ({NAME}) (.*)$")
TYPE = re.compile(rf"^# TYPE ({NAME}) (counter|gauge|histogram|summary|untyped)$")


def parse_exposition(text: str) -> dict:
    assert text.endswith("\n"), "exposition must end with a newline"
    families: dict[str, dict] = {}
    current = None
    for line in text[:-1].split("\n"):
        assert line, "blank lines are not allowed"
        if help_match := HELP.match(line):
            name = help_match.group(1)
            assert name not in families, f"family {name} declared twice"
            families[name] = {"help": help_match.group(2), "type": None, "samples": {}}
            current = name
            continue
        if type_match := TYPE.match(line):
            name = type_match.group(1)
            assert name == current and families[name]["type"] is None, line
            assert not families[name]["samples"], f"TYPE after samples for {name}"
            families[name]["type"] = type_match.group(2)
            continue
        assert not line.startswith("#"), f"unknown comment line: {line!r}"
        sample = SAMPLE.match(line)
        assert sample, f"not a valid sample line: {line!r}"
        name, label_text, value = sample.group(1), sample.group(2) or "", sample.group(7)
        assert name == current, f"sample {name} outside its family block"
        labels = tuple(re.findall(LABEL, label_text))
        assert len({k for k, _ in labels}) == len(labels), f"duplicate label in {line!r}"
        number = float(value)
        assert math.isfinite(number), line
        assert labels not in families[name]["samples"], f"duplicate series {line!r}"
        families[name]["samples"][labels] = number
    return families


def scrape(client: TestClient) -> dict:
    reply = client.get("/metrics", headers=AUTH)
    assert reply.status_code == 200
    assert reply.headers["content-type"].startswith("text/plain; version=0.0.4")
    families = parse_exposition(reply.text)
    assert set(families) == FAMILIES
    assert all(f["type"] == "gauge" and f["help"] for f in families.values())
    return {name: f["samples"] for name, f in families.items()}


def app_for(path, **kwargs) -> TestClient:
    return TestClient(create_app(path, token=TOKEN, **kwargs))


def write(path, now=None, **changes) -> dict:
    snap = FakeBot().step(now=now)
    snap["bot"].update(changes.pop("bot", {}))
    snap["safety"].update(changes.pop("safety", {}))
    write_state_file(path, snap)
    return snap


def one_hot(samples: dict, label: str, chosen: str, values) -> None:
    assert samples == {((label, v),): float(v == chosen) for v in values}


def test_metrics_needs_the_token(tmp_path):
    client = app_for(tmp_path / "state.json")
    assert client.get("/metrics").status_code == 401
    assert (
        client.get("/metrics", headers={"Authorization": "Bearer " + "x" * 32}).status_code == 401
    )
    assert client.get("/metrics/", follow_redirects=False).status_code == 401
    assert client.get("/metrics", headers=AUTH).status_code == 200


def test_ok_status_exposes_every_series(tmp_path):
    path = tmp_path / "state.json"
    snap = write(path)
    metrics = scrape(app_for(path))
    one_hot(metrics["mlc_bot_status"], "status", "ok", STATUSES)
    one_hot(metrics["mlc_bot_state"], "state", snap["bot"]["state"], BOT_STATES)
    assert metrics["mlc_safety_tripped"] == {}
    assert metrics["mlc_live_mode"] == {(): 0.0}
    assert 0 <= metrics["mlc_state_age_seconds"][()] < 5


def test_stale_status_keeps_the_last_state_and_its_age(tmp_path):
    path = tmp_path / "state.json"
    write(path, now=time.time() - 60, bot={"state": "running"})
    metrics = scrape(app_for(path))
    one_hot(metrics["mlc_bot_status"], "status", "stale", STATUSES)
    one_hot(metrics["mlc_bot_state"], "state", "running", BOT_STATES)
    assert 59 < metrics["mlc_state_age_seconds"][()] < 70


@pytest.mark.parametrize("status", ["no_bot", "invalid", "unreadable"])
def test_status_without_a_snapshot_has_no_state_or_safety_series(tmp_path, status):
    path = tmp_path / "state.json"
    if status == "invalid":
        path.write_text(json.dumps({"schema_version": 1}))
    if status == "unreadable":
        os.mkfifo(path)
    started = time.monotonic()
    metrics = scrape(app_for(path, state_read_timeout_s=0.2))
    assert time.monotonic() - started < 2
    one_hot(metrics["mlc_bot_status"], "status", status, STATUSES)
    for name in FAMILIES - {"mlc_bot_status"}:
        assert metrics[name] == {}, name


def test_tripped_safety_rules_each_give_one_series(tmp_path):
    path = tmp_path / "state.json"
    write(path, bot={"state": "paused"}, safety={"tripped": ["hp_critical", "player_nearby"]})
    metrics = scrape(app_for(path))
    assert metrics["mlc_safety_tripped"] == {
        (("name", "hp_critical"),): 1.0,
        (("name", "player_nearby"),): 1.0,
    }
    one_hot(metrics["mlc_bot_state"], "state", "paused", BOT_STATES)


def test_bot_error_state_is_exposed(tmp_path):
    path = tmp_path / "state.json"
    write(path, bot={"state": "error"}, safety={"tripped": ["arduino_disconnected"]})
    metrics = scrape(app_for(path))
    one_hot(metrics["mlc_bot_status"], "status", "ok", STATUSES)
    one_hot(metrics["mlc_bot_state"], "state", "error", BOT_STATES)
    assert metrics["mlc_safety_tripped"] == {(("name", "arduino_disconnected"),): 1.0}


def test_live_mode_gauge_follows_the_snapshot():
    snap = FakeBot().step()
    snap["bot"]["live_mode"] = True
    text = render(snap, "ok", snap["ts"] + 1.5)
    families = parse_exposition(text)
    assert families["mlc_live_mode"]["samples"] == {(): 1.0}
    assert families["mlc_state_age_seconds"]["samples"] == {(): 1.5}


def test_label_values_are_escaped():
    snap = FakeBot().step()
    snap["safety"]["tripped"] = ['a"b\\c\nd']
    families = parse_exposition(render(snap, "ok", snap["ts"]))
    assert families["mlc_safety_tripped"]["samples"] == {(("name", 'a\\"b\\\\c\\nd'),): 1.0}


def test_label_sets_match_the_contract():
    schema = json.loads((REPO / "contract/state.v1.schema.json").read_text())
    bot_states = schema["properties"]["bot"]["properties"]["state"]["enum"]
    assert tuple(bot_states) == BOT_STATES


def test_metrics_never_sends_a_command(tmp_path, monkeypatch):
    sent = []

    class RecordingSocket:
        def __init__(self, *args, **kwargs):
            pass

        def send(self, cmd):
            sent.append(cmd)
            return {"ok": True}

    monkeypatch.setattr(agent_app, "BotSocket", RecordingSocket)
    path = tmp_path / "state.json"
    write(path, safety={"tripped": ["stuck"]})
    client = app_for(path)
    for _ in range(3):
        scrape(client)
    assert sent == []
    source = (REPO / "src/mlc/agent/metrics.py").read_text()
    for forbidden in ("BotSocket", "command", "serial", "firmware", "zmq"):
        assert forbidden not in source


@pytest.mark.parametrize(("age", "status"), [(0, "ok"), (60, "stale")])
def test_metrics_are_the_same_for_both_state_versions(tmp_path, age, status):
    path = tmp_path / "state.json"
    seen = []
    for scenario, version in (("old_bot", 1), ("hunt", 2), ("skills_closed", 2)):
        snap = FakeBot(scenario=scenario).step(now=time.time() - age)
        assert snap["schema_version"] == version
        write_state_file(path, snap)
        metrics = scrape(app_for(path))
        assert age <= metrics.pop("mlc_state_age_seconds")[()] < age + 5
        seen.append(metrics)
    one_hot(seen[0]["mlc_bot_status"], "status", status, STATUSES)
    assert seen[0] == seen[1] == seen[2]
