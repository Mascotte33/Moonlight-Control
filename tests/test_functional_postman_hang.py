import json
import os
import re
import time

import pytest
from postman_helpers import AGENTS, PWSH, pr

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

FLAG_NUMBERS = [1, 2, 8, 16, 32, 128, 256, 1024]


@pytest.fixture
def open_stdin():
    read, write = os.pipe()
    yield read
    os.close(read)
    os.close(write)


def stored_issues(state):
    return json.loads((state / "postman.json").read_text())["issues"]


def test_pass_ends_with_open_green_prs_and_an_issue_named_like_a_member_type(stack, open_stdin):
    run, _, _, data, _, state, _ = stack
    waiting = pr(number=261, head="bbb", checks="", branch="claude/issue-256")
    green = pr(number=260, review="APPROVE", test="PASS", branch="claude/issue-251")
    run([waiting, green], stdin=open_stdin, timeout=60)
    assert (data / "merged.txt").read_text().split() == ["260"]
    assert "256" in stored_issues(state)


def test_builder_exit_of_an_issue_named_like_a_member_type_ends_the_pass(stack, open_stdin):
    run, started, _, _, _, state, _ = stack
    run([], exits_txt="256 1\n", stdin=open_stdin, timeout=60)
    assert started() == ["256 0"]
    assert stored_issues(state)["256"]["crashes"] == 1


@pytest.mark.parametrize("number", FLAG_NUMBERS)
def test_issue_state_is_kept_for_every_member_type_number(stack, number):
    run, started, _, _, _, state, _ = stack
    red = pr(checks="FAILURE", branch=f"claude/issue-{number}")
    first = run([red])
    second = run([red])
    assert "Add-Member" not in first.stdout + first.stderr + second.stdout + second.stderr
    assert started() == [f"{number} 1"]
    assert stored_issues(state)[str(number)]["rung"] == 1


def stub_escalation(scripts, body):
    (scripts / "escalation.ps1").write_text(
        "param($Pr, $ExitCode, $State, $Issue, [switch]$FromBuilder, [switch]$Running, "
        "$Facts, $Now)\n" + body + "\n"
    )


def test_decision_loop_is_capped_and_reports_stalled_once_per_head(stack):
    run, _, inbox, data, scripts, *_ = stack
    stub_escalation(
        scripts,
        f'Add-Content "{data}/rounds.txt" $Pr.number\n'
        '[pscustomobject]@{ set = [pscustomobject]@{}; actions = @(); need = "updated" }',
    )
    prs = [pr(number=15), pr(number=16, head="bbb", branch="claude/issue-14")]
    run(prs, timeout=60)
    rounds = (data / "rounds.txt").read_text().split()
    assert rounds.count("15") == rounds.count("16") == 8
    run(prs, timeout=60)
    stalled = [m for m in inbox() if "| STALLED |" in m]
    assert [m.split(" | ")[1] for m in stalled] == ["PR #15", "PR #16"]
    assert "decision loop" in stalled[0]


def test_hung_pass_ends_itself_and_the_next_run_works(stack):
    run, _, inbox, data, scripts, *_ = stack
    real = (scripts / "escalation.ps1").read_text()
    stub_escalation(scripts, "Start-Sleep -Seconds 300")
    green = pr(review="APPROVE", test="PASS")
    started_at = time.monotonic()
    run([green], code=-9, extra=["-DeadlineSec", "10"], timeout=90)
    assert time.monotonic() - started_at < 60
    assert [m for m in inbox() if m.startswith("postman | run | STALLED |")]
    (scripts / "escalation.ps1").write_text(real)
    run([green])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_deadline_still_ends_the_pass_when_the_inbox_cannot_be_written(stack):
    run, _, _, _, scripts, state, _ = stack
    (state / "inbox").write_text("not a directory")
    stub_escalation(scripts, "Start-Sleep -Seconds 300")
    run([pr(review="APPROVE", test="PASS")], code=-9, extra=["-DeadlineSec", "10"], timeout=90)


def test_deadline_spares_the_builders_the_pass_started():
    deadline = (AGENTS / "deadline.ps1").read_text()
    assert "Name<>'wsl.exe'" in deadline
    assert "/PID $own" not in deadline


def test_default_deadline_is_shorter_than_the_task_time_limit():
    deadline = re.search(r"\$DeadlineSec = (\d+)", (AGENTS / "postman.ps1").read_text())
    task = (AGENTS / "install-postman-task.ps1").read_text()
    limit = re.search(r"ExecutionTimeLimit \(New-TimeSpan -Minutes (\d+)\)", task)
    assert int(deadline[1]) < int(limit[1]) * 60


def test_hidden_launcher_never_waits_for_a_prompt():
    assert "-NonInteractive" in (AGENTS / "run-hidden.vbs").read_text()


def test_pass_that_finishes_in_time_is_not_held_open_by_the_deadline(stack):
    run, *_ = stack
    started_at = time.monotonic()
    run([], extra=["-DeadlineSec", "300"])
    assert time.monotonic() - started_at < 60
