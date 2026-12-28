import json
import os
import signal
import subprocess
import urllib.request
from pathlib import Path

import pytest
import yaml

import mlc.observability.alert_stack as alert_stack
import mlc.observability.compose_cli as compose_cli
import mlc.observability.fake_stack as fake_stack
import mlc.observability.fault_cycle as fault_cycle
import mlc.observability.fault_sim as fault_sim
from mlc.hil.sigterm import TerminatedError
from mlc.observability.alert_stack import AlertStack
from mlc.observability.errors import FaultSimError, RefusedError
from mlc.observability.fake_stack import FakeStack
from mlc.observability.fake_telegram import FakeTelegram
from mlc.observability.faults import FAULTS
from mlc.observability.live_mode_guard import refuse_live_bot, refuse_live_env
from mlc.observability.ports import free_ports
from mlc.observability.repo_files import STACK
from mlc.observability.rule_windows import rule_windows, seconds
from mlc.observability.teardown import run_all, signals_ignored
from mlc.observability.waiting import wait_until

REPO = Path(__file__).resolve().parents[1]
WINDOWS = rule_windows(STACK / "rules" / "mlc.yml")


def snapshot(live=False, state="running"):
    return {"status": "ok", "snapshot": {"bot": {"state": state, "live_mode": live}}}


class World:
    def __init__(self, *, live=False, fires=True, resolves=True, tells=True, releases=True):
        self.live, self.fires, self.resolves = live, fires, resolves
        self.tells, self.sends_x = tells, releases
        self.active, self.messages, self.calls, self.count = set(), [], [], 0

    def state(self):
        return snapshot(self.live)

    def running(self):
        return True

    def agent_up(self):
        return True

    def releases(self):
        return self.count

    def alerts(self, state=None):
        return set(self.active)

    def told(self, status, alert, since=0):
        return [m for m in self.messages[since:] if m == f"{status} {alert}"]

    def inject(self, alert):
        self.calls.append("inject")
        self.count += self.sends_x
        if self.fires:
            self.active.add(alert)
            if self.tells:
                self.messages.append(f"firing {alert}")

    def clear(self, alert):
        self.calls.append("clear")
        if self.resolves:
            self.active.discard(alert)
            self.messages.append(f"resolved {alert}")


@pytest.fixture
def fast(monkeypatch):
    for name in ("MARGIN_S", "PUSH_S", "RELEASE_S"):
        monkeypatch.setattr(fault_cycle, name, 0)


def cycle(world, fault=FAULTS[0]):
    fake = fault_cycle.Fault(
        fault.name,
        fault.alert,
        lambda s: s.inject(fault.alert),
        lambda s: s.clear(fault.alert),
        fault.releases,
    )
    return fault_cycle.run_fault(fake, 0, world, world, world)


@pytest.mark.parametrize("fault", FAULTS, ids=lambda f: f.name)
def test_a_cycle_records_firing_resolve_and_messages(fast, fault):
    result = cycle(World(), fault)
    assert result["alert"] == fault.alert
    assert result["push"] == [f"firing {fault.alert}", f"resolved {fault.alert}"]
    assert result["live_mode"] is False


@pytest.mark.parametrize(
    ("world", "reason"),
    [
        (World(fires=False), "did not fire"),
        (World(resolves=False), "did not resolve"),
        (World(tells=False), "no FIRING push message"),
        (World(releases=False), "did not release all inputs"),
    ],
)
def test_a_failed_wait_names_the_alert(fast, world, reason):
    with pytest.raises(FaultSimError, match=f"MlcBotStopped.*{reason}"):
        cycle(world)


def test_a_bot_that_turned_live_gets_no_fault(fast):
    world = World(live=True)
    with pytest.raises(RefusedError, match="live_mode"):
        cycle(world)
    assert world.calls == []


def test_the_five_faults_cover_the_issue_and_have_a_rule():
    assert [f.alert for f in FAULTS] == [
        "MlcBotStopped",
        "MlcBotError",
        "MlcBotStale",
        "MlcSafetyTripped",
        "MlcAgentDown",
    ]
    assert all(WINDOWS[f.alert] > 0 for f in FAULTS)
    assert WINDOWS["MlcSafetyTripped"] == 30
    assert {f.name for f in FAULTS if f.releases} == {"bot-stopped", "bot-error", "safety-trip"}
    assert fault_cycle.MARGIN_S == 60


def test_rule_durations():
    assert [seconds(d) for d in ("0m", "30s", "2h")] == [0, 30, 7200]
    with pytest.raises(FaultSimError, match="1m30s"):
        seconds("1m30s")


def test_wait_until_retries_errors_and_reports_the_last_one():
    answers = iter([ConnectionRefusedError("nope"), ValueError("bad json"), True])

    def probe():
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value

    assert wait_until("never", probe, 10) >= 1
    with pytest.raises(FaultSimError, match="MlcX did not fire within 0 s .*down"):
        wait_until("MlcX did not fire", lambda: (_ for _ in ()).throw(OSError("down")), 0)


@pytest.mark.parametrize("value", ["true", "1", "", "False"])
def test_live_env_is_refused_before_anything_starts(monkeypatch, capsys, value):
    monkeypatch.setenv("MLC_LIVE_MODE", value)
    monkeypatch.setattr(fault_sim, "simulate", lambda *_: pytest.fail("started"))
    with pytest.raises(SystemExit) as exited:
        fault_sim.main([])
    assert exited.value.code == 2
    assert "MLC_LIVE_MODE" in capsys.readouterr().err


@pytest.mark.parametrize("state", [snapshot(True), {"status": "no_bot", "snapshot": None}, {}])
def test_only_an_explicit_live_mode_false_is_accepted(state):
    refuse_live_env({})
    refuse_live_bot(snapshot(False))
    with pytest.raises(RefusedError):
        refuse_live_bot(state)


@pytest.mark.parametrize(
    ("error", "code"),
    [(FaultSimError("MlcBotError did not fire"), 1), (TimeoutError("timed out"), 1)]
    + [(subprocess.TimeoutExpired("agent", 10), 1), (RefusedError("live"), 2)]
    + [(TerminatedError("signal 15"), 143), (KeyboardInterrupt(), 130)],
)
def test_exit_codes_and_partial_report(monkeypatch, tmp_path, error, code):
    monkeypatch.delenv("MLC_LIVE_MODE", raising=False)

    def simulate(_faults, _out, results):
        results.append({"fault": "bot-stopped"})
        raise error

    monkeypatch.setattr(fault_sim, "simulate", simulate)
    with pytest.raises(SystemExit) as exited:
        fault_sim.main(["--out", str(tmp_path / "out")])
    assert exited.value.code == code
    report = json.loads((tmp_path / "out" / "fault-sim.json").read_text())
    assert report == {"exit": code, "faults": [{"fault": "bot-stopped"}]}


@pytest.mark.parametrize("error", [TimeoutError("timed out"), ValueError("not json")])
def test_an_unanswered_command_names_the_command(tmp_path, monkeypatch, error):
    stack = FakeStack(tmp_path, 1)

    def request(*_):
        raise error

    monkeypatch.setattr(stack, "_request", request)
    with pytest.raises(FaultSimError, match=f"agent did not confirm 'stop': {error}"):
        stack.command("stop")


class FakeParts:
    def __init__(self, monkeypatch, *, start_error=None, stop_error=None):
        self.calls, self.work = [], None
        parts = self

        class Stack:
            token = "t"  # noqa: S105 - placeholder

            def __init__(self, work, _port):
                parts.work = work

            def start(self):
                parts.calls.append("stack up")

            def state(self):
                return snapshot()

            def stop(self):
                parts.calls.append("stack down")
                if stop_error:
                    raise stop_error

        class Alerts:
            def __init__(self, *_, **__):
                pass

            def start(self):
                parts.calls.append("alerts up")
                if start_error:
                    raise start_error

            def stop(self):
                parts.calls.append("alerts down")

        class Hub:
            def __init__(self, *_, **__):
                pass

            def start(self, _subscription):
                parts.calls.append("hub up")

            def stop(self):
                parts.calls.append("hub down")

        monkeypatch.setattr(fault_sim, "HubProcess", Hub)
        monkeypatch.setattr(fault_sim, "FakeStack", Stack)
        monkeypatch.setattr(fault_sim, "AlertStack", Alerts)


@pytest.mark.parametrize("error", [FaultSimError("up failed"), TerminatedError("signal 15")])
def test_everything_is_torn_down_when_the_stack_fails_to_start(monkeypatch, error):
    parts = FakeParts(monkeypatch, start_error=error)
    with pytest.raises(type(error)):
        fault_sim.simulate([], None, [])
    assert parts.calls == [
        "stack up",
        "hub up",
        "alerts up",
        "stack down",
        "alerts down",
        "hub down",
    ]
    assert not parts.work.exists()


def test_a_failed_teardown_step_does_not_skip_the_rest_and_fails_the_run(monkeypatch, capsys):
    parts = FakeParts(monkeypatch, stop_error=FaultSimError("bot exited without releasing"))
    with pytest.raises(FaultSimError, match="teardown failed"):
        fault_sim.simulate([], None, [])
    assert parts.calls[-2:] == ["alerts down", "hub down"]
    assert not parts.work.exists()
    assert "without releasing" in capsys.readouterr().err


def test_teardown_ignores_a_second_signal_and_restores_the_handlers():
    before = signal.getsignal(signal.SIGTERM)
    with signals_ignored():
        os.kill(os.getpid(), signal.SIGTERM)
        assert run_all([lambda: 1 / 0, lambda: None]) == ["division by zero"]
    assert signal.getsignal(signal.SIGTERM) is before


def stack_in(tmp_path):
    ports = {"prometheus_port": 1111, "alertmanager_port": 2222, "hub_port": 3333}
    return AlertStack(tmp_path, agent=(4444, "secret"), **ports)


def test_generated_files_listen_on_loopback_and_keep_the_real_config(tmp_path):
    stack_in(tmp_path).prepare()
    text = (tmp_path / "compose.override.yml").read_text()
    assert text.count("ports: !reset []") == 2
    services = yaml.safe_load(text.replace("!reset ", ""))["services"]
    base = yaml.safe_load((STACK / "compose.yml").read_text())["services"]
    for name, port in (("prometheus", 1111), ("alertmanager", 2222)):
        listen = f"--web.listen-address=127.0.0.1:{port}"
        assert services[name]["command"] == [*base[name]["command"], listen]
        assert services[name]["restart"] == "no"
    assert "--cluster.listen-address=" in services["alertmanager"]["command"]
    real = yaml.safe_load((STACK / "prometheus.yml").read_text())
    ours = yaml.safe_load((tmp_path / "prometheus.yml").read_text())
    assert ours.pop("alerting") != real.pop("alerting")
    assert ours == real
    targets = json.loads((tmp_path / "targets" / "agents.json").read_text())
    assert targets == [{"targets": ["127.0.0.1:4444"], "labels": {"worker": "fault-sim"}}]
    alertmanager = yaml.safe_load((tmp_path / "alertmanager.yml").read_text())
    assert not [r for r in alertmanager["receivers"] if "telegram_configs" in r]
    hooks = [w for r in alertmanager["receivers"] for w in r.get("webhook_configs", [])]
    assert [w["url"] for w in hooks] == ["http://127.0.0.1:3333/api/alertmanager"]
    assert [w["send_resolved"] for w in hooks] == [True]
    secret = hooks[0]["http_config"]["authorization"]["credentials_file"]
    assert services["alertmanager"]["volumes"] == [f"{tmp_path / 'hub_alert_secret'}:{secret}:ro"]


def test_a_real_telegram_setting_in_the_shell_never_reaches_the_simulation(tmp_path, monkeypatch):
    monkeypatch.setenv("MLC_TELEGRAM_API", "https://api.telegram.org")
    monkeypatch.setenv("MLC_TELEGRAM_TOKEN", "real")
    monkeypatch.setenv("MLC_TELEGRAM_CHAT_ID", "99")
    stack_in(tmp_path).prepare()
    assert "api.telegram.org" not in (tmp_path / "alertmanager.yml").read_text()
    seen = {}
    monkeypatch.setattr(fake_stack.subprocess, "Popen", lambda _argv, **kw: seen.update(kw["env"]))
    FakeStack(tmp_path, 4444)._spawn("agent", "mlc.agent.app")
    assert not [k for k in seen if "TELEGRAM" in k]
    assert seen["MLC_BIND"] == "127.0.0.1"


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def test_teardown_repeats_down_until_nothing_is_left(tmp_path, monkeypatch):
    stack = stack_in(tmp_path)
    (tmp_path / "compose.override.yml").write_text("")
    downs = []
    monkeypatch.setattr(stack, "compose", lambda *a: downs.append(a) or done())
    listings = iter(["", "vol1\n", "", "", "", ""])
    monkeypatch.setattr(alert_stack, "run_docker", lambda *_: done(out=next(listings)))
    stack.stop()
    assert len(downs) == 2
    assert all(d[:2] == ("down", "-v") for d in downs)


def test_teardown_that_leaves_a_volume_is_an_error(tmp_path, monkeypatch):
    stack = stack_in(tmp_path)
    (tmp_path / "compose.override.yml").write_text("")
    monkeypatch.setattr(stack, "compose", lambda *_: done())
    monkeypatch.setattr(
        alert_stack, "run_docker", lambda *a: done(out="vol1" if a[0] == "volume" else "")
    )
    with pytest.raises(FaultSimError, match="teardown left .*volume vol1"):
        stack.stop()


def test_compose_runs_from_the_pinned_image_when_the_plugin_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(compose_cli, "run_docker", lambda *_: done(0))
    assert compose_cli.compose_prefix(tmp_path, ["A"]) == ["compose"]
    monkeypatch.setattr(compose_cli, "run_docker", lambda *_: done(1))
    prefix = compose_cli.compose_prefix(tmp_path, ["A"])
    assert prefix[-3:] == [compose_cli.CLI_IMAGE, "docker", "compose"]
    assert f"{tmp_path}:{tmp_path}:ro" in prefix
    assert compose_cli.CLI_IMAGE in (REPO / ".github" / "workflows" / "ci.yml").read_text()


def test_fake_telegram_records_messages_and_matches_whole_alert_names():
    telegram = FakeTelegram(*free_ports(1))
    telegram.start()
    try:
        text = "RESOLVED fault-sim: MlcBotError (critical)\nFIRING fault-sim: MlcBotStale (warning)"
        request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
            f"http://127.0.0.1:{telegram.port}/bot0:x/sendMessage",
            data=json.dumps({"chat_id": 1, "text": text}).encode(),
        )
        with urllib.request.urlopen(request, timeout=5) as reply:  # noqa: S310 - fixed loopback URL
            assert json.loads(reply.read())["ok"] is True
    finally:
        telegram.stop()
    assert telegram.lines("FIRING", "MlcBotStale")
    assert telegram.lines("RESOLVED", "MlcBotError")
    assert not telegram.lines("FIRING", "MlcBotError")
    assert not telegram.lines("FIRING", "MlcBot")
    assert not telegram.lines("FIRING", "MlcBotStale", since=1)


def test_the_fake_stack_stops_with_a_release_even_with_a_frozen_bot(ipc_root):
    stack = FakeStack(ipc_root, *free_ports(1))
    try:
        stack.start()
        assert stack.state()["snapshot"]["bot"]["live_mode"] is False
        stack.command("stop")
        assert stack.releases() == 1
        stack.command("resume")
        stack.freeze_bot()
    finally:
        stack.stop()
    assert stack.releases() == 2
    assert all(p.poll() is not None for p in stack.procs.values())


def test_ci_runs_every_fault_and_keeps_the_evidence():
    job = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())["jobs"][
        "fault-sim"
    ]
    runs = [s["run"] for s in job["steps"] if "run" in s]
    assert len(runs) == 1
    assert "mlc-fault-sim --out" in runs[0]
    assert "--fault " not in runs[0]
    assert job["steps"][-1]["if"] == "always()"
    slowest_firing = sum(WINDOWS[f.alert] + fault_cycle.MARGIN_S for f in FAULTS) / 60
    assert job["timeout-minutes"] > slowest_firing
