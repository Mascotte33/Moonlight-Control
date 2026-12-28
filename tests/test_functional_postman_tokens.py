import shutil
import subprocess

import pytest
from postman_helpers import AGENTS, PWSH, tokens_commits

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

MISSING = "[]"


def stale(inbox):
    return [m for m in inbox() if "| TOKENS-STALE |" in m]


def feed(data, text):
    (data / "tokens-commits.json").write_text(text)


@pytest.mark.parametrize(
    ("commits", "reason"),
    [(MISSING, "is missing"), (tokens_commits(25), "is 25 h old")],
    ids=["missing", "25h-old"],
)
def test_stale_token_file_sends_exactly_one_line(stack, commits, reason):
    run, _, inbox, data, *_ = stack
    feed(data, commits)
    run([])
    run([])
    assert len(stale(inbox)) == 1
    assert reason in stale(inbox)[0]


@pytest.mark.parametrize("hours", [0, 23, 24.2], ids=["new", "23h", "export-still-running"])
def test_fresh_token_file_sends_nothing(stack, hours):
    run, _, inbox, data, *_ = stack
    feed(data, tokens_commits(hours))
    run([])
    assert stale(inbox) == []


def test_next_outage_after_a_recovery_is_reported_again(stack):
    run, _, inbox, data, *_ = stack
    for commits in (MISSING, tokens_commits(0), tokens_commits(25)):
        feed(data, commits)
        run([])
    assert len(stale(inbox)) == 2


def test_failed_read_neither_reports_nor_ends_the_outage(stack):
    run, _, inbox, data, *_ = stack
    feed(data, MISSING)
    (data / "tokens-down").write_text("")
    run([])
    assert stale(inbox) == []
    (data / "tokens-down").unlink()
    run([])
    (data / "tokens-down").write_text("")
    run([])
    (data / "tokens-down").unlink()
    run([])
    assert len(stale(inbox)) == 1


@pytest.mark.parametrize(
    "reply", ["not json", '[{"commit": {}}]', '["x"]'], ids=["not-json", "no-date", "not-a-row"]
)
def test_unreadable_reply_neither_reports_nor_ends_the_outage(stack, reply):
    run, _, inbox, data, *_ = stack
    for commits in (MISSING, reply, MISSING):
        feed(data, commits)
        run([])
    assert len(stale(inbox)) == 1


def test_postman_ensures_the_agent_tasks_even_when_wsl_is_down(stack):
    run, _, _, data, *_ = stack
    (data / "wsl-fail").write_text("")
    run([], code=1)
    assert (data / "ensured.txt").read_text().split() == ["run"]


def test_failing_task_install_is_logged_and_the_run_goes_on(stack):
    run, _, inbox, data, _, state, _ = stack
    (data / "ensure-fails").write_text("")
    feed(data, MISSING)
    run([])
    assert "register refused" in (state / "ensure.log").read_text()
    assert len(stale(inbox)) == 1


@pytest.mark.parametrize(
    ("present", "execute", "expected"),
    [
        (False, "wscript.exe", ["tokens"]),
        (True, "wscript.exe", []),
        (True, r"C:\WINDOWS\System32\wscript.exe", []),
        (True, "powershell.exe", ["panel", "postman", "tokens", "wsl", "watchdog"]),
    ],
    ids=["missing", "present", "present-full-path", "other-program"],
)
def test_ensure_installs_only_missing_or_wrong_tasks(tmp_path, present, execute, expected):
    shutil.copy(AGENTS / "ensure-agent-tasks.ps1", tmp_path)
    for name in ("panel", "postman", "tokens", "wsl", "watchdog"):
        (tmp_path / f"install-{name}-task.ps1").write_text(
            f"Add-Content '{tmp_path / 'installed.txt'}' '{name}'\n"
        )
    action = (
        f"[pscustomobject]@{{ Actions = @([pscustomobject]@{{ Execute = '{execute}'; "
        "Arguments = 'write-panel.ps1 postman.ps1 run-tokens.ps1 keep-wsl.ps1 watchdog.ps1' }) }"
    )
    hidden = "$true" if present else "($TaskName -ne 'Moonlight Control Token Export')"
    command = (
        f"function Get-ScheduledTask {{ param($TaskName, $ErrorAction) if ({hidden}) "
        f"{{ {action} }} }}; "
        "function New-Object { $s = [pscustomobject]@{}; $s | Add-Member ScriptMethod "
        "CreateShortcut { [pscustomobject]@{ TargetPath = 'wscript.exe'; "
        "Arguments = 'open-panel.ps1' } } -PassThru }; "
        f"& '{tmp_path / 'ensure-agent-tasks.ps1'}'"
    )
    subprocess.run(  # noqa: S603 - fixed argv, stubbed tasks
        [PWSH, "-NoProfile", "-Command", command], check=True, capture_output=True, timeout=60
    )
    installed = tmp_path / "installed.txt"
    assert (installed.read_text().split() if installed.exists() else []) == expected
