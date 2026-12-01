import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "scripts" / "agents"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

NOW = "2026-12-01T12:00:00"


def decide(task, state=None):
    script = (
        f". '{AGENTS / 'watchdog-decision.ps1'}'; "
        f"$t = '{json.dumps(task)}' | ConvertFrom-Json; "
        f"$s = '{json.dumps(state or {'alerted': False, 'failures': 0})}' | ConvertFrom-Json; "
        "if ($t.LastRunTime) { $t.LastRunTime = [datetime]$t.LastRunTime }; "
        f"Get-WatchdogDecision -Task $t -State $s -Now ([datetime]'{NOW}') "
        "| ConvertTo-Json -Depth 4"
    )
    cmd = [PWSH, "-NoProfile", "-Command", script]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True)  # noqa: S603
    return json.loads(out.stdout)


def task(**kw):
    base = {
        "Exists": True,
        "Enabled": True,
        "LastRunTime": "2026-12-01T11:58:00",
        "LastTaskResult": 0,
    }
    return {**base, **kw}


def test_healthy_task_gives_no_alert():
    assert decide(task())["action"] == "none"


def test_missing_task_alerts_once_then_stays_silent():
    first = decide({"Exists": False})
    assert first["action"] == "alert"
    assert decide({"Exists": False}, first["state"])["action"] == "none"


def test_disabled_task_alerts_once_then_stays_silent():
    first = decide(task(Enabled=False))
    assert first["action"] == "alert"
    assert decide(task(Enabled=False), first["state"])["action"] == "none"


def test_stale_last_run_alerts_once_then_stays_silent():
    stale = task(LastRunTime="2026-12-01T11:40:00")
    first = decide(stale)
    assert first["action"] == "alert"
    assert decide(stale, first["state"])["action"] == "none"


def test_long_run_that_just_ended_is_not_stale():
    ended = task(State="Ready", LastTaskResult=0, LastRunTime="2026-12-01T11:53:00")
    assert decide(ended)["action"] == "none"


def test_run_exactly_eleven_minutes_old_is_not_stale():
    assert decide(task(LastRunTime="2026-12-01T11:49:00"))["action"] == "none"


def test_ready_task_older_than_eleven_minutes_alerts():
    assert decide(task(State="Ready", LastRunTime="2026-12-01T11:48:00"))["action"] == "alert"


def test_ready_task_reporting_267009_still_counts_failures():
    odd = task(State="Ready", LastTaskResult=267009)
    first = decide(odd)
    assert first["state"]["failures"] == 1
    assert decide(odd, first["state"])["action"] == "alert"


def test_failure_reason_shows_result_as_hex():
    first = decide(task(LastTaskResult=267014))
    assert "0x41306" in decide(task(LastTaskResult=267014), first["state"])["reason"]


def test_single_failure_waits_for_a_second():
    first = decide(task(LastTaskResult=1))
    assert first["action"] == "none"
    second = decide(task(LastTaskResult=1), first["state"])
    assert second["action"] == "alert"
    assert decide(task(LastTaskResult=1), second["state"])["action"] == "none"


def test_success_between_failures_resets_the_count():
    first = decide(task(LastTaskResult=1))
    assert decide(task(), first["state"])["state"] is None
    again = decide(task(LastTaskResult=1), decide(task(), first["state"])["state"])
    assert again["action"] == "none"
    assert again["state"]["failures"] == 1


def test_running_task_over_two_checks_is_not_a_failure():
    running = task(State="Running", LastTaskResult=267009)
    first = decide(running)
    assert first["action"] == "none"
    assert decide(running, first["state"])["action"] == "none"


def test_running_for_seven_minutes_is_not_stale():
    running = task(State="Running", LastTaskResult=267009, LastRunTime="2026-12-01T11:53:00")
    assert decide(running)["action"] == "none"


def test_running_for_over_eleven_minutes_alerts():
    running = task(State="Running", LastTaskResult=267009, LastRunTime="2026-12-01T11:48:00")
    assert decide(running)["action"] == "alert"


def test_task_that_has_not_run_yet_is_not_a_failure():
    fresh = task(LastTaskResult=267011)
    first = decide(fresh)
    assert first["action"] == "none"
    assert decide(fresh, first["state"])["action"] == "none"


@pytest.mark.parametrize("content", ["", "{not json", "null"])
def test_corrupt_state_file_falls_back_to_default(tmp_path, content):
    state_file = tmp_path / "watchdog.json"
    state_file.write_text(content)
    script = (
        f". '{AGENTS / 'watchdog-decision.ps1'}'; "
        f"Read-WatchdogState '{state_file}' | ConvertTo-Json"
    )
    out = subprocess.run([PWSH, "-NoProfile", "-Command", script], capture_output=True, text=True)  # noqa: S603
    assert json.loads(out.stdout) == {"alerted": False, "failures": 0}


def test_ensure_agent_tasks_installs_the_watchdog():
    text = (AGENTS / "ensure-agent-tasks.ps1").read_text()
    assert 'Test-HiddenTask "Moonlight Control Watchdog" "watchdog.ps1"' in text
    assert "install-watchdog-task.ps1" in text


def test_recovery_sends_one_notice_and_clears_state():
    alerted = {"alerted": True, "failures": 0}
    recovered = decide(task(), alerted)
    assert recovered["action"] == "recover"
    assert recovered["state"] is None
    assert decide(task(), recovered["state"])["action"] == "none"


def test_installer_supports_force_and_scripts_have_no_listener():
    text = (AGENTS / "install-watchdog-task.ps1").read_text()
    assert "[switch]$Force" in text
    for name in ("watchdog.ps1", "watchdog-decision.ps1", "install-watchdog-task.ps1"):
        body = (AGENTS / name).read_text()
        assert "HttpListener" not in body and "TcpListener" not in body


def test_never_run_task_alerts_as_stale():
    never = task(LastRunTime="1999-11-30T00:00:00", LastTaskResult=267011)
    assert decide(never)["action"] == "alert"


def test_alert_persists_through_a_single_failed_run_then_recovers():
    alerted = decide(task(Enabled=False))["state"]
    assert decide(task(LastTaskResult=1), alerted)["action"] == "recover"


def test_failure_streak_keeps_state_alerted_and_silent():
    second = decide(task(LastTaskResult=1), {"alerted": False, "failures": 1})
    assert second["action"] == "alert"
    third = decide(task(LastTaskResult=1), second["state"])
    assert third["action"] == "none"
    assert third["state"]["alerted"] is True
