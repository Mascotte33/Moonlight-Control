from __future__ import annotations

import argparse
import os
import signal

import pytest
from test_canary_check import CANARY, Canary, go, machine

from mlc.hil.sigterm import TerminatedError, sigterm_raises
from mlc.observability import canary_check
from mlc.observability.errors import FaultSimError
from mlc.observability.listeners import listener_problems
from mlc.observability.notifications import phone_sends


@pytest.fixture
def canary() -> Canary:
    return Canary()


def bot_calls(c: Canary) -> list[str]:
    return [x for x in c.calls if x.split()[0] in ("stop", "start")]


def test_real_sigterm_mid_alert_wait_exits_143_and_starts_the_bot_again(canary, tmp_path):
    real_wait = canary.wait

    def wait(what, probe, timeout_s):
        if not canary.running:
            os.kill(os.getpid(), signal.SIGTERM)
        return real_wait(what, probe, timeout_s)

    canary.wait = wait
    with sigterm_raises():
        code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 143
    assert bot_calls(canary) == ["stop canary", "start canary"]
    assert canary.running
    assert "FAIL check: interrupted" in report.lines
    assert (report.out / "summary.txt").read_text().strip()
    assert "FAILED" in (report.out / "issue-comment.md").read_text()


def test_terminated_inside_the_stop_call_still_starts_the_bot(canary, tmp_path):
    real_stop = canary.stop_bot

    def stop(host):
        real_stop(host)
        raise TerminatedError("signal 15")

    canary.stop_bot = stop
    code, _ = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 143
    assert bot_calls(canary) == ["stop canary", "start canary"]
    assert canary.running


def test_unexpected_error_after_the_stop_still_starts_the_bot(canary, tmp_path):
    def broken(host, state):
        if "stop canary" not in canary.calls:
            return set()
        raise RuntimeError("prometheus returned something odd")

    canary.host_alerts = broken
    with pytest.raises(RuntimeError):
        go(canary, tmp_path, skip_fault_sim=True)
    assert bot_calls(canary) == ["stop canary", "start canary"]
    assert canary.running


def test_ctrl_c_while_waiting_for_state_after_the_inline_start_retries_the_start(canary, tmp_path):
    real_wait = canary.wait

    def wait(what, probe, timeout_s):
        if "/state" in what and canary.calls.count("start canary") == 1:
            raise KeyboardInterrupt
        return real_wait(what, probe, timeout_s)

    canary.wait = wait
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 130
    assert bot_calls(canary) == ["stop canary", "start canary", "start canary"]
    assert report.lines[-2].startswith("PASS bot")


def test_bot_not_back_on_state_is_a_fail_and_reported(canary, tmp_path):
    real_wait = canary.wait

    def wait(what, probe, timeout_s):
        if "/state" in what:
            raise FaultSimError(f"{what} within {timeout_s:g} s")
        return real_wait(what, probe, timeout_s)

    canary.wait = wait
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any("start moonlight-bot on canary by hand" in line for line in report.lines)
    assert "FAILED" in (report.out / "issue-comment.md").read_text()


def test_alert_that_never_resolves_fails_with_the_bot_running(canary, tmp_path):
    canary.host_alerts = lambda host, state: (
        {"MlcBotStopped"} if "stop canary" in canary.calls else set()
    )
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any("still firing for worker-example" in line for line in report.lines)
    assert bot_calls(canary) == ["stop canary", "start canary"]


def test_resolved_send_missing_fails(canary, tmp_path):
    real_start = canary.start_bot

    def start(host):
        sent = canary.sent
        rc = real_start(host)
        canary.sent = sent
        return rc

    canary.start_bot = start
    code, report = go(canary, tmp_path, skip_fault_sim=True)
    assert code == 1
    assert any("phone RESOLVED send" in line for line in report.lines)


@pytest.mark.parametrize(
    "groups",
    [
        '[["100.64.0.10:8787"]]',
        '[{"targets": ["100.64.0.10:8787"], "labels": null}]',
        '[{"targets": ["100.64.0.10:8787"], "labels": {"role": "canary"}}]',
        '{"targets": ["100.64.0.10:8787"]}',
        "not json",
    ],
)
def test_malformed_scrape_list_fails_with_evidence_and_never_touches_the_bot(
    canary, tmp_path, monkeypatch, groups
):
    targets = tmp_path / "stack" / "targets"
    targets.mkdir(parents=True)
    (targets / "agents.json").write_text(groups)
    monkeypatch.setattr(canary_check, "STACK", tmp_path / "stack")
    code, report = go(canary, tmp_path)
    assert code == 1
    assert report.lines[0].startswith("FAIL check")
    assert (report.out / "summary.txt").exists()
    assert bot_calls(canary) == []


def test_stack_not_ready_and_compose_failure_fail_before_the_bot(canary, tmp_path):
    real_run = canary.run

    def run(argv):
        done = real_run(argv)
        if argv[:2] == ["docker", "compose"]:
            done.returncode, done.stderr = 1, "no such file"
        return done

    canary.run = run
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "compose up exited 1" in report.lines[1]
    assert bot_calls(canary) == []


def test_canary_target_down_fails_before_the_bot(canary, tmp_path):
    canary.target_up = lambda instance: False
    code, report = go(canary, tmp_path)
    assert code == 1
    assert any("100.64.0.10:8787 not up in Prometheus" in line for line in report.lines)
    assert bot_calls(canary) == []


def test_fault_sim_failure_fails_before_the_bot(canary, tmp_path):
    real_run = canary.run

    def run(argv):
        done = real_run(argv)
        if "--out" in argv:
            done.returncode = 1
        return done

    canary.run = run
    code, report = go(canary, tmp_path)
    assert code == 1
    assert any("mlc-fault-sim exited 1" in line for line in report.lines)
    assert bot_calls(canary) == []


def test_wsl_restart_fails_when_the_last_service_is_not_unless_stopped(
    canary, tmp_path, monkeypatch
):
    stack = tmp_path / "stack"
    (stack / "targets").mkdir(parents=True)
    (stack / "targets" / "agents.json").write_text(
        '[{"targets": ["100.64.0.10:8787"], "labels": {"worker": "worker-example"}}]'
    )
    (stack / "compose.yml").write_text(
        "services:\n"
        "  prometheus: {restart: unless-stopped}\n"
        "  alertmanager: {restart: unless-stopped}\n"
        "  grafana: {restart: always}\n"
    )
    monkeypatch.setattr(canary_check, "STACK", stack)
    _, report = go(canary, tmp_path, skip_fault_sim=True)
    assert report.lines[-1].startswith("FAIL wsl-restart")


def test_wsl_restart_fails_when_docker_is_not_enabled(canary, tmp_path):
    real_run = canary.run

    def run(argv):
        done = real_run(argv)
        if argv[0] == "systemctl":
            done.stdout = "disabled\n"
        return done

    canary.run = run
    _, report = go(canary, tmp_path, skip_fault_sim=True)
    assert report.lines[-1].startswith("FAIL wsl-restart: docker disabled")


def test_ss_failure_fails_the_listener_step(canary, tmp_path):
    real_run = canary.run

    def run(argv):
        done = real_run(argv)
        if argv[0] == "ss":
            done.returncode, done.stdout, done.stderr = 127, "", "ss: not found"
        return done

    canary.run = run
    code, report = go(canary, tmp_path)
    assert code == 1
    assert "ss: not found" in report.lines[-2]
    assert bot_calls(canary) == []


REAL_SS = """State  Recv-Q Send-Q Local Address:Port  Peer Address:PortProcess
LISTEN 0      4096       127.0.0.1:9093       0.0.0.0:*
LISTEN 0      4096       127.0.0.1:9090       0.0.0.0:*
LISTEN 0      4096       127.0.0.1:3000       0.0.0.0:*
LISTEN 0      4096   127.0.0.53%lo:53         0.0.0.0:*
LISTEN 0      4096            [::]:22            [::]:*
"""


def test_listener_problems_reads_the_real_iproute2_layout():
    assert listener_problems(REAL_SS) == []


@pytest.mark.parametrize(
    "extra",
    [
        "LISTEN 0 4096 0.0.0.0:3000 0.0.0.0:*",
        "LISTEN 0 4096 [::]:3000 [::]:*",
        "LISTEN 0 4096 [::ffff:0.0.0.0]:3000 [::]:*",
    ],
)
def test_a_second_wildcard_listener_on_the_last_port_is_caught(extra):
    assert listener_problems(REAL_SS + extra + "\n")


def test_phone_sends_reads_a_real_alertmanager_metrics_page():
    page = """# HELP alertmanager_notifications_failed_total Failed notifications.
# TYPE alertmanager_notifications_failed_total counter
alertmanager_notifications_failed_total{integration="email",reason="other"} 4
alertmanager_notifications_failed_total{integration="webhook",reason="clientError"} 0
alertmanager_notifications_failed_total{integration="webhook",reason="other"} 0
alertmanager_notifications_failed_total{integration="webhook",reason="serverError"} 1
# HELP alertmanager_notifications_total Attempted notifications.
# TYPE alertmanager_notifications_total counter
alertmanager_notifications_total{integration="email"} 7
alertmanager_notifications_total{integration="webhook"} 5
alertmanager_notifications_total{integration="pushover"} 2
"""
    sends = phone_sends(page)
    assert (sends.total, sends.failed) == (5.0, 1.0)


def test_live_mode_probe_is_the_first_call_and_live_true_stops_compose(canary, tmp_path):
    seen: list[int] = []

    def live(host, token):
        seen.append(len(canary.calls))
        return True

    m = machine(canary)
    m.live_mode = live
    out = tmp_path / "out"
    out.mkdir()
    env = tmp_path / ".env"
    env.write_text("x=1\n")
    args = argparse.Namespace(env_file=env, skip_fault_sim=False)
    assert canary_check.check(args, m, CANARY, canary_check.Report(out)) == 2
    assert seen == [0]
    assert canary.calls == []


@pytest.mark.parametrize(
    "groups",
    [
        '[{"targets": ["100.64.0.10:8787"], "labels": {"worker": ""}}]',
        '[{"targets": ["100.64.0.10:8787"], "labels": {"worker": null}}]',
        '[{"targets": ["100.64.0.10:8787"]}]',
        '[{"targets": ["100.64.0.11:8787"], "labels": {"worker": "w2"}}, 7]',
        '[{"targets": null, "labels": {"worker": "w2"}}]',
        "[]",
    ],
)
def test_scrape_list_without_a_usable_canary_worker_fails_before_the_bot(
    canary, tmp_path, monkeypatch, groups
):
    targets = tmp_path / "stack" / "targets"
    targets.mkdir(parents=True)
    (targets / "agents.json").write_text(groups)
    monkeypatch.setattr(canary_check, "STACK", tmp_path / "stack")
    code, report = go(canary, tmp_path)
    assert code == 1
    assert report.lines[0].startswith("FAIL check")
    assert (report.out / "summary.txt").exists()
    assert (report.out / "issue-comment.md").exists()
    assert bot_calls(canary) == []


def test_canary_worker_reads_the_canary_group_after_other_workers(tmp_path):
    path = tmp_path / "agents.json"
    path.write_text(
        '[{"targets": ["100.64.0.11:8787"], "labels": {"worker": "w2"}},'
        ' {"targets": ["100.64.0.12:8787", "100.64.0.10:8787"], "labels": {"worker": "w1"}}]'
    )
    assert canary_check.canary_worker(path, CANARY) == "w1"
