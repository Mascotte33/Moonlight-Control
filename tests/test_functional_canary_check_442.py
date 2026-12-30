"""Functional coverage for #442: the canary check and the alert a real clean stop raises."""

from __future__ import annotations

import json
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from test_canary_check import CANARY, WORKER, Canary, go, machine

from mlc.agent.app import STALE_AFTER_S, create_app
from mlc.observability import canary_check, waiting
from mlc.observability.notifications import PhoneSends
from mlc.observability.prometheus_api import PrometheusApi

ROOT = Path(__file__).parents[1]
OBSERVABILITY = ROOT / "infra" / "observability"


def rules() -> list[dict]:
    doc = yaml.safe_load((OBSERVABILITY / "rules" / "mlc.yml").read_text())
    return [r for g in doc["groups"] for r in g["rules"]]


def seconds(value: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([sm])", value).groups()
    return int(number) * {"s": 1, "m": 60}[unit]


def matching_alerts(metrics: str) -> set[str]:
    true_series = {
        line.rsplit(" ", 1)[0] for line in metrics.splitlines() if line.rsplit(" ", 1)[-1] == "1"
    }
    found = set()
    for rule in rules():
        match = re.fullmatch(r"(mlc_bot_\w+)\{(\w+)=\"(\w+)\"\} == 1", rule["expr"])
        if match and f'{match[1]}{{{match[2]}="{match[3]}"}}' in true_series:
            found.add(rule["alert"])
    return found


def test_clean_stop_of_a_real_fake_bot_leaves_state_and_raises_only_mlcbotstale():
    run_dir = Path(tempfile.mkdtemp(prefix="mlc442-"))
    state_file = run_dir / "state.json"
    bot = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [
            sys.executable,
            "-m",
            "mlc.sim.fake_bot",
            "--state-file",
            str(state_file),
            "--state-endpoint",
            f"ipc://{run_dir}/t",
            "--command-endpoint",
            f"ipc://{run_dir}/c",
        ]
    )
    try:
        deadline = time.monotonic() + 20
        while not state_file.exists():
            assert bot.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        bot.send_signal(signal.SIGTERM)
        bot.wait(timeout=20)
        assert json.loads(state_file.read_text())["bot"]["live_mode"] is False
        client = TestClient(create_app(state_file, token="t"))  # noqa: S106 - test token
        auth = {"Authorization": "Bearer t"}
        deadline = time.monotonic() + STALE_AFTER_S + 15
        while client.get("/health", headers=auth).json()["bot"] != "stale":
            assert time.monotonic() < deadline
            time.sleep(0.2)
        alerts = matching_alerts(client.get("/metrics", headers=auth).text)
        assert alerts == {"MlcBotStale"}
        assert alerts <= canary_check.BOT_DOWN_ALERTS
    finally:
        if bot.poll() is None:
            bot.kill()
            bot.wait()
        shutil.rmtree(run_dir, ignore_errors=True)


def test_fire_wait_covers_stale_threshold_scrape_hold_and_evaluation():
    prom = yaml.safe_load((OBSERVABILITY / "prometheus.yml").read_text())["global"]
    hold = next(r for r in rules() if r["alert"] == "MlcBotStale")["for"]
    worst = STALE_AFTER_S + seconds(prom["scrape_interval"]) + seconds(hold)
    worst += 2 * seconds(prom["evaluation_interval"])
    assert canary_check.FIRE_S > worst


def test_both_send_waits_cover_the_configured_group_interval():
    route = yaml.safe_load((OBSERVABILITY / "alertmanager.yml").read_text())["route"]
    held = seconds(route["group_interval"])
    assert seconds(route["group_wait"]) + held < canary_check.SEND_S
    assert held < canary_check.RESOLVED_SEND_S


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, s: float) -> None:
        self.now += s


@pytest.fixture
def clock(monkeypatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=lambda: c.now, sleep=c.sleep))
    return c


def timed_run(clock: Clock, tmp_path, delay_s: float):
    canary = Canary()
    stopped_at: list[float] = []
    stop = canary.stop_bot

    def stop_bot(host: str) -> int:
        stopped_at.append(clock.now)
        return stop(host)

    canary.stop_bot = stop_bot
    canary.wait = waiting.wait_until

    def sends() -> PhoneSends:
        held = stopped_at and clock.now - stopped_at[0] < delay_s
        return PhoneSends(0 if held else canary.sent, 0)

    m = machine(canary)
    m.sends = sends
    out = tmp_path / "out"
    out.mkdir()
    env = tmp_path / ".env"
    env.write_text("X=1\n")
    report = canary_check.Report(out)
    args = SimpleNamespace(env_file=env, skip_fault_sim=True)
    return canary, canary_check.check(args, m, CANARY, report), report


@pytest.mark.parametrize("delay_s", [251, 330])
def test_send_delayed_like_the_real_canary_passes_on_the_real_wait(clock, tmp_path, delay_s):
    canary, code, report = timed_run(clock, tmp_path, delay_s)
    assert code == 0, report.lines
    assert canary.running


def test_send_later_than_the_wait_fails_on_the_firing_send_and_restarts(clock, tmp_path):
    canary, code, report = timed_run(clock, tmp_path, 10_000)
    assert code == 1
    assert any("phone FIRING send within 420 s" in line for line in report.lines), report.lines
    assert canary.calls.count("start canary") == 1 and canary.running


class PrometheusStub(BaseHTTPRequestHandler):
    alerts: list[dict] = []

    def do_GET(self) -> None:
        body = json.dumps({"status": "success", "data": {"alerts": self.alerts}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def alert(name: str, host: str, state: str) -> dict:
    return {
        "labels": {"alertname": name, "host": host, "severity": "warning", "worker": host},
        "annotations": {},
        "state": state,
        "activeAt": "2026-12-29T15:09:09Z",
        "value": "1e+00",
    }


@pytest.mark.parametrize(
    ("alerts", "passes"),
    [
        ([alert("MlcBotStale", WORKER, "firing")], True),
        ([alert("MlcBotStale", WORKER, "pending")], False),
        ([alert("MlcBotStale", "another-worker", "firing")], False),
        ([alert("MlcBotInvalid", WORKER, "firing")], False),
    ],
)
def test_only_this_workers_firing_stale_alert_counts_through_the_real_api(tmp_path, alerts, passes):
    server = ThreadingHTTPServer(("127.0.0.1", 0), PrometheusStub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        canary = Canary()
        api = PrometheusApi(server.server_port)

        def host_alerts(host: str, state: str) -> set[str]:
            PrometheusStub.alerts = [] if canary.running else alerts
            return api.host_alerts(host, state)

        canary.host_alerts = host_alerts
        code, report = go(canary, tmp_path, skip_fault_sim=True)
        assert code == (0 if passes else 1), report.lines
        if not passes:
            assert f"no bot-down alert firing for {WORKER}" in " ".join(report.lines)
        assert canary.running
    finally:
        server.shutdown()
        server.server_close()


def test_feature_map_names_the_alert_a_real_stop_raises():
    text = (ROOT / "verify" / "features" / "canary-check.md").read_text()
    assert "a clean stop of the bot raises `MlcBotStale`" in text
    assert "agent report `no_bot`" not in text
