import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "scripts" / "agents" / "status-snapshot.ps1"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

WRAPPER = r"""
param($Snapshot, $Plan, $PausedUntil)
function gh { "[]" }
function Get-ScheduledTaskInfo {
    [pscustomobject]@{ LastRunTime = (Get-Date).AddHours(-1); LastTaskResult = 0 }
}
$dir = Join-Path $env:LOCALAPPDATA "moonlight-control"
New-Item -ItemType Directory -Force $dir | Out-Null
$db = Join-Path $dir "postman.json"
@{ pausedUntil = [long]$PausedUntil; openPrs = @(1, 2) } | ConvertTo-Json | Set-Content $db
$pr = [pscustomobject]@{
    number = 9; title = "Stuck"; url = "https://x/pull/9"; headRefName = "claude/issue-4"
    mergeable = "MERGEABLE"; tester = "PASS"; reviewer = "APPROVE"
    labels = @([pscustomobject]@{ name = "needs-human" })
    statusCheckRollup = @([pscustomobject]@{ status = "COMPLETED"; conclusion = "FAILURE" })
}
$data = [pscustomobject]@{ lead = [pscustomobject]@{ runs = @() }; builders = @() }
$usage = [pscustomobject]@{}
& $Snapshot -Data $data -Issues @() -Prs @($pr) -Milestones @() -Usage $usage `
    -AllIssues @() -PlanPath $Plan | ConvertTo-Json -Depth 6
"""


def snapshot(tmp_path, paused_until):
    wrapper = tmp_path / "wrap.ps1"
    wrapper.write_text(WRAPPER)
    plan = tmp_path / "plan.md"
    plan.write_text("| 1 | Machine hardening |\n")
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-File", str(wrapper), str(SNAPSHOT), str(plan), str(paused_until)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    assert "Get-Ci" not in out.stderr, out.stderr
    return json.loads(out.stdout)


def postman(snap):
    return next(a for a in snap["agents"] if a["role"] == "postman")


def test_needs_you_reports_red_ci_for_needs_human_pr(tmp_path):
    needs = snapshot(tmp_path, 0)["needs_you"]
    if isinstance(needs, dict):
        needs = [needs]
    assert len(needs) == 1
    assert needs[0]["why"] == "CI red. CI red, tester PASS, reviewer APPROVE."


def test_postman_ignores_pause_that_already_ended(tmp_path):
    task = postman(snapshot(tmp_path, 1_700_000_000))["task"]
    assert task.startswith("Watching 2 open PRs"), task


def test_postman_shows_pause_still_in_force(tmp_path):
    task = postman(snapshot(tmp_path, 4_102_444_800))["task"]
    assert task.startswith("Paused until "), task
