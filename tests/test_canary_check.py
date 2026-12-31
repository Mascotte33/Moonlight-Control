from __future__ import annotations

import argparse
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from fastapi.testclient import TestClient
from own_port import serving

from mlc.agent.app import STALE_AFTER_S, create_app
from mlc.deploy.ansible_run import START_BOT, STOP_BOT
from mlc.deploy.checks import failed_check
from mlc.deploy.hosts import Host
from mlc.observability import canary_check
from mlc.observability.canary_check import Machine, Report, check
from mlc.observability.errors import FaultSimError
from mlc.observability.listeners import listener_problems
from mlc.observability.notifications import PhoneSends, phone_sends
from mlc.observability.prometheus_api import PrometheusApi
from mlc.sim.fake_bot import FakeBot, write_state_file

CANARY = Host("canary", "100.64.0.10", 8787)
WORKER = "worker-example"
SS_OK = """State Recv-Q Send-Q Local Address:Port Peer Address:Port
LISTEN 0 4096 127.0.0.1:9090 0.0.0.0:*
LISTEN 0 4096 127.0.0.1:9093 0.0.0.0:*
LISTEN 0 4096 127.0.0.1:3000 0.0.0.0:*
LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*
"""


class Canary:
    def __init__(self) -> None:
        self.running = True
        self.calls: list[str] = []
        self.sent = 0
        self.failed = 0
        self.live: bool | None = False
        self.ss = SS_OK
        self.fires = True
        self.stop_rc = 0
        self.start_rc = 0
        self.fail_sends = False
        self.interrupt_after_stop = False

    def stop_bot(self, host: str) -> int:
        self.calls.append(f"stop {host}")
        if self.stop_rc == 0:
            self.running = False
            if self.fires:
                self.sent += 1
                self.failed += int(self.fail_sends)
        return self.stop_rc

    def start_bot(self, host: str) -> int:
        self.calls.append(f"start {host}")
        if self.start_rc == 0:
            if not self.running and self.fires:
                self.sent += 1
            self.running = True
        return self.start_rc

    def bot_journal(self, host: str) -> str:
        return "moonlight-bot: released inputs (X)\n"

    def run(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(" ".join(argv[:2]))
        out = {"ss": self.ss, "systemctl": "enabled\n"}.get(argv[0], "")
        return subprocess.CompletedProcess(argv, 0, out, "")

    def host_alerts(self, host: str, state: str) -> set[str]:
        assert host == WORKER
        return {"MlcBotStale"} if self.fires and not self.running and state == "firing" else set()

    def recent_alerts(self, host: str, window_s: float) -> set[str]:
        assert host == WORKER
        return set()

    def target_up(self, instance: str) -> bool:
        return instance == "100.64.0.10:8787"

    def wait(self, what, probe, timeout_s):
        if self.interrupt_after_stop and not self.running:
            raise KeyboardInterrupt
        if probe():
            return 1.0
        raise FaultSimError(f"{what} within {timeout_s:g} s")


@pytest.fixture
def canary() -> Canary:
    return Canary()


def machine(c: Canary) -> Machine:
    return Machine(
        ansible=c,
        token="t",  # noqa: S106 - fake agent token for the fake canary
        run=c.run,
        http_ok=lambda url: True,
        prometheus=c,
        sends=lambda: PhoneSends(c.sent, c.failed),
        live_mode=lambda host, token: c.live,
        agent_failure=lambda host, token: None if c.running else "state: no_bot",
        wait=c.wait,
    )


def go(
    c: Canary,
    tmp_path,
    skip_fault_sim: bool = False,
    agent_failure: Callable[[Host, str], str | None] | None = None,
) -> tuple[int, Report]:
    env = tmp_path / ".env"
    env.write_text("MLC_OBS_RETENTION=30d\n")
    out = tmp_path / "out"
    out.mkdir()
    report = Report(out)
    args = argparse.Namespace(env_file=env, skip_fault_sim=skip_fault_sim)
    m = machine(c)
    if agent_failure:
        m.agent_failure = agent_failure
    return check(args, m, CANARY, report), report


def test_full_run_passes_stops_then_starts_the_bot_and_writes_evidence(canary, tmp_path):
    code, report = go(canary, tmp_path)
    assert code == 0
    assert [c for c in canary.calls if c.split()[0] in ("stop", "start")] == [
        "stop canary",
        "start canary",
    ]
    assert canary.running and canary.sent == 2
    steps = [line.split(":")[0] for line in report.lines]
    assert steps == [
        "PASS preflight",
        "PASS stack",
        "PASS listeners",
        "PASS scrape",
        "PASS fault-sim",
        "PASS alert",
        "PASS bot",
        "PASS resolve",
        "PASS wsl-restart",
    ]
    for name in ("summary.txt", "issue-comment.md", "listeners.txt", "bot-journal-stop.txt"):
        assert (report.out / name).exists()
    assert "passed" in (report.out / "issue-comment.md").read_text()


OBSERVABILITY = Path(__file__).parents[1] / "infra" / "observability"


class KeptStateCanary(Canary):
    def __init__(self, state_file: Path) -> None:
        super().__init__()
        self.state_file = state_file
        self.agent = TestClient(create_app(state_file, token="t"))  # noqa: S106 - test token
        self.statuses: list[str] = []
        self.write_state(age_s=0)

    def write_state(self, age_s: float) -> None:
        write_state_file(self.state_file, FakeBot().step() | {"ts": time.time() - age_s})

    def stop_bot(self, host: str) -> int:
        rc = super().stop_bot(host)
        self.write_state(age_s=STALE_AFTER_S + 60)
        return rc

    def start_bot(self, host: str) -> int:
        rc = super().start_bot(host)
        self.write_state(age_s=0)
        return rc

    def host_alerts(self, host: str, state: str) -> set[str]:
        headers = {"Authorization": "Bearer t"}
        status = self.agent.get("/health", headers=headers).json()["bot"]
        self.statuses.append(status)
        rules = yaml.safe_load((OBSERVABILITY / "rules" / "mlc.yml").read_text())
        expr = f'mlc_bot_status{{status="{status}"}} == 1'
        return {r["alert"] for g in rules["groups"] for r in g["rules"] if r["expr"] == expr}


def test_stopped_bot_that_keeps_its_state_file_passes_on_the_stale_alert(tmp_path):
    canary = KeptStateCanary(tmp_path / "state.json")
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 0, report.lines
    assert canary.state_file.exists()
    assert canary.statuses == ["ok", "stale", "ok"]
    assert any(line.startswith("PASS alert") for line in report.lines)
    assert any(line.startswith("PASS resolve") for line in report.lines)


@pytest.mark.parametrize("alert", ["MlcBotStale", "MlcNoBot", "MlcBotStopped"])
def test_every_bot_down_alert_passes_and_must_resolve(canary, tmp_path, alert):
    canary.host_alerts = lambda host, state: set() if canary.running else {alert}
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 0, report.lines


def test_firing_send_held_back_by_the_group_interval_still_passes(canary, tmp_path):
    route = yaml.safe_load((OBSERVABILITY / "alertmanager.yml").read_text())["route"]
    assert route["group_interval"] == "5m"
    held_s = 5 * 60 + route_seconds(route["group_wait"])
    real_wait = canary.wait
    timeouts: dict[str, float] = {}

    def wait(what, probe, timeout_s):
        timeouts[what] = timeout_s
        return real_wait(what, probe, timeout_s)

    canary.wait = wait
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 0, report.lines
    assert timeouts["phone FIRING send"] >= held_s


def route_seconds(value: str) -> int:
    assert value.endswith("s")
    return int(value[:-1])


def test_already_stale_canary_fails_without_stopping_the_bot(tmp_path):
    canary = KeptStateCanary(tmp_path / "state.json")
    canary.write_state(age_s=STALE_AFTER_S + 60)
    with serving(create_app(canary.state_file, token="t")) as port:  # noqa: S106 - test token
        probed = Host("canary", "127.0.0.1", port)
        code, report = go(
            canary,
            tmp_path,
            skip_fault_sim=True,
            agent_failure=lambda host, token: failed_check(probed, token),
        )
    assert code == 1
    assert any("status is 'stale'" in line for line in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


def recent_window(seconds_since_firing: float):
    def recent_alerts(host: str, window_s: float) -> set[str]:
        return {"MlcBotStale"} if seconds_since_firing <= window_s else set()

    return recent_alerts


@pytest.mark.parametrize("alert", ["MlcBotStale", "MlcNoBot", "MlcBotStopped"])
def test_bot_down_alert_resolved_just_before_fails_without_stopping(canary, tmp_path, alert):
    canary.recent_alerts = lambda host, window_s: {alert}
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any(f"{alert} fired for {WORKER}" in line for line in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


@pytest.mark.parametrize(("ago_s", "code"), [(1, 1), (300, 1), (330, 1), (600, 0)])
def test_recent_window_covers_the_group_interval(canary, tmp_path, ago_s, code):
    canary.recent_alerts = recent_window(ago_s)
    got, report = go(canary, tmp_path, skip_fault_sim=True)
    assert got == code, report.lines


def test_unrelated_recent_alert_does_not_block_the_stop(canary, tmp_path):
    canary.recent_alerts = lambda host, window_s: {"MlcBotInvalid"}
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 0, report.lines


@contextmanager
def prometheus_answering(
    body: bytes,
    status: int = 200,
    seen: list[str] | None = None,
    hang: threading.Event | None = None,
):
    class Stub(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if seen is not None:
                seen.append(self.path)
            if hang is not None:
                hang.wait(30)
                return
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield PrometheusApi(server.server_port)
    finally:
        server.shutdown()
        server.server_close()


RESOLVED_ALERT_HISTORY = (
    b'{"status":"success","data":{"resultType":"vector","result":[{"metric":{'
    b'"alertname":"MlcBotStopped","alertstate":"firing","host":"fault-sim",'
    b'"instance":"127.0.0.1:42387","job":"mlc-agent","severity":"warning",'
    b'"state":"stopped","worker":"fault-sim"},"value":[1798672990.401,"1"]}]}}'
)


def test_real_prometheus_history_of_a_resolved_alert_blocks_the_stop(canary, tmp_path):
    seen: list[str] = []
    with prometheus_answering(RESOLVED_ALERT_HISTORY, seen=seen) as api:
        canary.recent_alerts = api.recent_alerts
        code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any("MlcBotStopped fired for" in line for line in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)
    assert parse_qs(urlsplit(seen[0]).query)["query"] == [
        'count_over_time(ALERTS{alertstate="firing",host="worker-example"}[360s])'
    ]


@pytest.mark.parametrize(
    ("body", "status", "reason"),
    [
        (b"not json", 200, "Expecting value"),
        (b"{}", 200, "'data'"),
        (b'{"data": null}', 200, "unexpected Prometheus query answer"),
        (b'{"data": {}}', 200, "'result'"),
        (b'{"data": {"result": null}}', 200, "unexpected Prometheus query answer"),
        (b'{"data": {"result": [7]}}', 200, "unexpected Prometheus query answer"),
        (b'{"data": {"result": [{}]}}', 200, "'metric'"),
        (b'{"data": {"result": [{"metric": {}}]}}', 200, "'alertname'"),
        (b'{"status": "error"}', 400, "HTTP Error 400"),
    ],
)
def test_bad_prometheus_history_answer_fails_without_stopping(
    canary, tmp_path, body, status, reason
):
    with prometheus_answering(body, status) as api:
        canary.recent_alerts = api.recent_alerts
        code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any(x.startswith("FAIL check") and reason in x for x in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


def test_hung_prometheus_history_query_fails_without_stopping(canary, tmp_path):
    release = threading.Event()
    with prometheus_answering(b"{}", hang=release) as api:
        canary.recent_alerts = api.recent_alerts
        try:
            code, report = go(canary, tmp_path, skip_fault_sim=True)
        finally:
            release.set()
    assert code == 1
    assert "FAIL check: timed out" in report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


def test_bot_down_alert_listed_after_other_alerts_blocks_the_stop(canary, tmp_path):
    body = (
        b'{"data": {"result": [{"metric": {"alertname": "MlcBotInvalid"}},'
        b' {"metric": {"alertname": "MlcNoBot"}}]}}'
    )
    with prometheus_answering(body) as api:
        canary.recent_alerts = api.recent_alerts
        code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any("MlcNoBot fired for" in line for line in report.lines), report.lines


@pytest.mark.parametrize("alert", ["MlcBotStale", "MlcNoBot", "MlcBotStopped"])
def test_bot_down_alert_firing_before_the_stop_fails_without_stopping(canary, tmp_path, alert):
    canary.host_alerts = lambda host, state: {alert}
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any(f"{alert} already firing" in line for line in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


def test_skip_fault_sim_does_not_run_it(canary, tmp_path):
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 0
    assert not any("fault-sim" in line for line in report.lines)


@pytest.mark.parametrize("live", [True, None])
def test_live_mode_not_false_is_refused_before_any_action(canary, tmp_path, live):
    canary.live = live
    code, report = go(canary, tmp_path)
    assert code == 2
    assert canary.calls == []
    assert report.lines[0].startswith("REFUSED preflight")


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("LISTEN 0 4096 0.0.0.0:9090 0.0.0.0:*", "9090 listens on 0.0.0.0"),
        ("LISTEN 0 4096 [::]:3000 [::]:*", "3000 listens on ::"),
        ("LISTEN 0 4096 *:9093 *:*", "9093 listens on *"),
        ("LISTEN 0 4096 192.168.1.5:9090 0.0.0.0:*", "9090 listens on 192.168.1.5"),
    ],
)
def test_wildcard_or_lan_listener_fails_before_the_bot_is_touched(canary, tmp_path, line, problem):
    canary.ss = SS_OK + line + "\n"
    code, report = go(canary, tmp_path)
    assert code == 1
    assert problem in report.lines[-2]
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)


def test_alert_that_never_fires_fails_and_the_bot_is_started_again(canary, tmp_path):
    canary.fires = False
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "no bot-down alert firing" in " ".join(report.lines)
    assert canary.calls.count("start canary") == 1 and canary.running


def test_failed_phone_send_fails_and_the_bot_is_started_again(canary, tmp_path):
    canary.fail_sends = True
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "failed 1 phone send" in " ".join(report.lines)
    assert canary.running


def test_ctrl_c_after_the_stop_starts_the_bot_again(canary, tmp_path):
    canary.interrupt_after_stop = True
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 130
    bot = [c for c in canary.calls if c.split()[0] in ("stop", "start")]
    assert bot == ["stop canary", "start canary"]
    assert canary.running


def test_failed_stop_still_tries_to_start_the_bot(canary, tmp_path):
    canary.stop_rc = 4
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "stopping moonlight-bot on canary exited 4" in " ".join(report.lines)
    assert "start canary" in canary.calls


def test_failed_restart_is_reported_as_a_manual_step(canary, tmp_path):
    canary.start_rc = 3
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "start moonlight-bot on canary by hand" in " ".join(report.lines)


def test_scrape_list_without_the_canary_fails_before_compose(canary, tmp_path, monkeypatch):
    targets = tmp_path / "stack" / "targets"
    targets.mkdir(parents=True)
    (targets / "agents.json").write_text('[{"targets": ["100.64.0.99:8787"]}]')
    monkeypatch.setattr(canary_check, "STACK", tmp_path / "stack")
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "does not list the canary" in report.lines[0]
    assert canary.calls == ["systemctl is-enabled"]


def test_missing_env_file_fails_before_compose(canary, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    args = argparse.Namespace(env_file=tmp_path / "nope.env", skip_fault_sim=False)
    code = check(args, machine(canary), CANARY, Report(out))
    assert code == 1
    assert canary.calls[0] == "systemctl is-enabled"


def test_listener_problems_accepts_loopback_and_tailscale_and_requires_every_port():
    assert listener_problems(SS_OK) == []
    tail = SS_OK.replace("127.0.0.1:3000", "100.101.1.2:3000")
    assert listener_problems(tail) == []
    assert listener_problems(SS_OK.replace("127.0.0.1:9093", "127.0.0.1:9999")) == [
        "nothing listens on 9093"
    ]


def test_phone_sends_sums_only_the_webhook_integration():
    text = """# HELP x
alertmanager_notifications_total{integration="webhook"} 3
alertmanager_notifications_total{integration="email"} 9
alertmanager_notifications_failed_total{integration="webhook",reason="other"} 1
alertmanager_notifications_failed_total{integration="webhook",reason="serverError"} 1
"""
    assert phone_sends(text) == PhoneSends(3.0, 2.0)


def test_bot_stop_and_start_run_as_the_bot_user_through_systemd():
    assert STOP_BOT.endswith("systemctl --user stop moonlight-bot")
    assert START_BOT.endswith("systemctl --user start moonlight-bot")
    assert STOP_BOT.split("systemctl")[0] == START_BOT.split("systemctl")[0]


def test_cli_refuses_when_live_mode_env_is_not_false(monkeypatch, capsys):
    monkeypatch.setenv("MLC_LIVE_MODE", "true")
    assert canary_check.run([]) == 2
    assert "refused" in capsys.readouterr().err


def test_cli_needs_a_token(monkeypatch, capsys):
    monkeypatch.delenv("MLC_LIVE_MODE", raising=False)
    monkeypatch.delenv("MLC_TOKEN", raising=False)
    assert canary_check.run([]) == 2
    assert "MLC_TOKEN" in capsys.readouterr().err
