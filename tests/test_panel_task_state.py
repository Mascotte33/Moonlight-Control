import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"
PWSH = shutil.which("pwsh")

WRAPPER = r"""
param($Snapshot, $Plan)
function gh { "[]" }
function Get-ScheduledTaskInfo {
    [pscustomobject]@{ LastRunTime = (Get-Date).AddHours(-1); LastTaskResult = 0 }
}
function Issue($n, $labels) {
    $named = @($labels | ForEach-Object { [pscustomobject]@{ name = $_ } })
    [pscustomobject]@{ number = $n; title = "t$n"; url = "https://x/$n"; labels = $named }
}
$open = @((Issue 2 @("in-progress")), (Issue 3 @("blocked")), (Issue 4 @("agent-ready")),
    (Issue 5 @()), (Issue 6 @()))
$all = @(1..6 | ForEach-Object {
    [pscustomobject]@{ number = $_; title = "t$_"; url = "https://x/$_"
        state = $(if ($_ -eq 1) { "CLOSED" } else { "OPEN" })
        milestone = [pscustomobject]@{ title = "Phase 1" } }
})
$pr = [pscustomobject]@{
    number = 9; title = "p"; url = "https://x/9"; headRefName = "claude/issue-6"
    mergeable = "MERGEABLE"; tester = "pending"; reviewer = "pending"
    labels = @(); statusCheckRollup = @()
}
$data = [pscustomobject]@{ lead = [pscustomobject]@{ runs = @() }; builders = @() }
& $Snapshot -Data $data -Issues $open -Prs @($pr) -Milestones @() -Usage ([pscustomobject]@{}) `
    -AllIssues $all -PlanPath $Plan | ConvertTo-Json -Depth 6
"""


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
def test_snapshot_gives_every_task_a_state(tmp_path):
    wrapper = tmp_path / "wrap.ps1"
    wrapper.write_text(WRAPPER)
    plan = tmp_path / "plan.md"
    plan.write_text("| 1 | Machine hardening |\n")
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-File", str(wrapper), str(AGENTS / "status-snapshot.ps1"), str(plan)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    phases = json.loads(out.stdout)["phases"]
    phase = phases[0] if isinstance(phases, list) else phases
    assert {t["number"]: t["state"] for t in phase["tasks"]} == {
        1: "done",
        2: "in progress",
        3: "blocked",
        4: "not started",
        5: "not started",
        6: "in progress",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_roadmap_writes_the_state_under_open_tasks():
    html = (AGENTS / "panel.html").read_text(encoding="utf-8")
    parts = [
        re.search(pattern, html, re.M | re.S).group(0)
        for pattern in (
            r"^const num = [^\n]*$",
            r"^function esc\([^\n]*$",
            r"^function renderRoadmap\(.*?^}$",
        )
    ]
    states = ["done", "in progress", "blocked", "not started", None]
    tasks = [
        {"number": i, "title": "<b>", "url": "https://x", "done": s == "done", "state": s}
        for i, s in enumerate(states, 1)
    ]
    phases = [{"number": 1, "name": "One", "status": "current", "tokens": 0, "tasks": tasks}]
    script = (
        "const box = {}; const document = { getElementById: () => box };\n"
        + "\n".join(parts)
        + f"\nrenderRoadmap({json.dumps(phases)}); console.log(box.innerHTML);"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        ["node", "-e", script],  # noqa: S607 - node from PATH
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert out.returncode == 0, out.stderr
    assert re.findall(r'class="rm-task ([\w-]+)"', out.stdout) == [
        "done",
        "in-progress",
        "blocked",
        "not-started",
        "not-started",
    ]
    assert re.findall(r'class="rm-state">([^<]+)<', out.stdout) == [
        "in progress",
        "blocked",
        "not started",
        "not started",
    ]
    assert "<b>" not in out.stdout
