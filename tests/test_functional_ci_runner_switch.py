import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SWITCH = ROOT / "scripts" / "agents" / "ci-runner-switch.ps1"
WORKFLOWS = ROOT / ".github" / "workflows"
PWSH = shutil.which("pwsh")
LOCAL = '["self-hosted","linux","control"]'
BILLING = "The job was not started because your spending limit needs to be increased."

DRIVER = r"""
param($Dir, $Script)
$global:dir = $Dir
function gh {
    $a = $args -join " "
    Add-Content "$global:dir/calls.txt" $a
    $global:LASTEXITCODE = 0
    if (Test-Path "$global:dir/gh-down") { $global:LASTEXITCODE = 1; return }
    switch -Wildcard ($a) {
        "variable get*" {
            if (Test-Path "$global:dir/var.txt") { Get-Content "$global:dir/var.txt" }
        }
        "variable set*" { Set-Content "$global:dir/var.txt" $args[4] }
        "variable delete*" { Remove-Item "$global:dir/var.txt" -ErrorAction SilentlyContinue }
        "run list*" { Get-Content "$global:dir/runs.json" -Raw }
        "run view*" { Get-Content "$global:dir/jobs.json" -Raw }
        "api *" { Get-Content "$global:dir/notes.txt" }
    }
}
$state = [pscustomobject]@{}
if (Test-Path "$Dir/state.json") { $state = Get-Content "$Dir/state.json" -Raw | ConvertFrom-Json }
$send = { param($a, $r, $res, $why, $l) Add-Content "$global:dir/sent.txt" "$res | $why" }
& $Script -State $state -Send $send
$state | ConvertTo-Json -Depth 6 | Set-Content "$Dir/state.json"
"""


def stamp(hours_ago):
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def switch(tmp_path):
    driver = tmp_path / "driver.ps1"
    driver.write_text(DRIVER)
    (tmp_path / "notes.txt").write_text(BILLING)
    (tmp_path / "jobs.json").write_text(
        json.dumps({"jobs": [{"databaseId": 9, "conclusion": "failure", "steps": []}]})
    )

    def run(runs):
        (tmp_path / "runs.json").write_text(json.dumps(runs))
        subprocess.run(  # noqa: S603 - fixed argv, stubbed gh
            [PWSH, "-NoProfile", "-File", str(driver), str(tmp_path), str(SWITCH)],
            check=True,
            timeout=60,
        )

    def read(name):
        f = tmp_path / name
        return f.read_text().split("\n")[:-1] if f.exists() else []

    return run, read, tmp_path


needs_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


@needs_pwsh
def test_spending_limit_message_also_switches_and_reruns_every_blocked_run(switch):
    run, read, d = switch
    run([{"databaseId": 41, "createdAt": stamp(1)}, {"databaseId": 42, "createdAt": stamp(2)}])
    assert read("var.txt") == [LOCAL]
    assert [c for c in read("calls.txt") if c.startswith("run rerun")] == [
        "run rerun 41 --failed",
        "run rerun 42 --failed",
    ]
    assert len(read("sent.txt")) == 1
    assert "2 run(s)" in read("sent.txt")[0]


@needs_pwsh
def test_blocked_run_older_than_six_hours_is_ignored(switch):
    run, read, d = switch
    run([{"databaseId": 41, "createdAt": stamp(7)}])
    assert read("var.txt") == []
    assert read("sent.txt") == []


@needs_pwsh
def test_job_that_started_steps_is_not_a_billing_block(switch):
    run, read, d = switch
    (d / "jobs.json").write_text(
        json.dumps({"jobs": [{"databaseId": 9, "conclusion": "failure", "steps": [{"n": 1}]}]})
    )
    run([{"databaseId": 41, "createdAt": stamp(1)}])
    assert read("var.txt") == []
    assert not any(c.startswith("run rerun") for c in read("calls.txt"))


@needs_pwsh
def test_github_down_changes_nothing_and_sends_nothing(switch):
    run, read, d = switch
    (d / "gh-down").write_text("")
    run([{"databaseId": 41, "createdAt": stamp(1)}])
    assert read("var.txt") == []
    assert read("sent.txt") == []
    writes = ("variable set", "variable delete", "run rerun")
    assert not any(c.startswith(writes) for c in read("calls.txt"))


@needs_pwsh
def test_probe_failure_switches_back_and_seen_runs_are_never_rerun_twice(switch):
    run, read, d = switch
    run([{"databaseId": 41, "createdAt": stamp(1)}])
    state = json.loads((d / "state.json").read_text())
    state["ciRunnerProbe"] = "2000-01-01"
    (d / "state.json").write_text(json.dumps(state))
    run([{"databaseId": 41, "createdAt": stamp(1)}])
    assert read("var.txt") == []
    run([{"databaseId": 41, "createdAt": stamp(1)}, {"databaseId": 50, "createdAt": stamp(0)}])
    assert read("var.txt") == [LOCAL]
    reruns = [c for c in read("calls.txt") if c.startswith("run rerun")]
    assert reruns == ["run rerun 41 --failed", "run rerun 50 --failed"]
    assert [m.split(" | ")[0] for m in read("sent.txt")] == ["INFRA", "INFO", "INFRA"]


def ci_runner_jobs():
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        for job in re.split(r"\n  (?=[\w-]+:\n)", wf.read_text())[1:]:
            if "vars.CI_RUNNER" in job:
                yield wf.name, job


def test_ci_runner_jobs_default_to_github_hosted_and_keep_forks_off():
    jobs = list(ci_runner_jobs())
    assert jobs
    for name, job in jobs:
        assert re.search(
            r"runs-on: \$\{\{ fromJSON\(\(github\.event\."
            r"(pull_request\.head\.repo|workflow_run\.head_repository)\.fork != true"
            r" && vars\.CI_RUNNER\) \|\| '\"ubuntu-24\.04\"'\) \}\}",
            job,
        ), name


def test_local_runner_labels_match_the_control_pc_runner():
    assert f"$local = '{LOCAL}'" in SWITCH.read_text()
    assert json.loads(LOCAL) == ["self-hosted", "linux", "control"]


def test_ci_runner_job_uploads_run_on_failure_or_cancel():
    for name, job in ci_runner_jobs():
        for step in job.split("\n      - ")[1:]:
            if "upload-artifact" in step and "name: progress-gif" not in step:
                assert re.search(r"if: .*(always\(\)|failure\(\) \|\| cancelled\(\))", step), name
