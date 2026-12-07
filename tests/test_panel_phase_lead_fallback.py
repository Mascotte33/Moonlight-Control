import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"
PWSH = shutil.which("pwsh")

pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

PLAN = "| 0 | Foundations |\n| 1 | Machine hardening (x) |\n| 2 | Moonlight integration PR: y |\n"

WRAPPER = r"""
param($Snapshot, $Plan, $Case)
function gh { "[]" }
function Get-ScheduledTaskInfo { $null }
$c = Get-Content $Case -Raw | ConvertFrom-Json
$data = [pscustomobject]@{ lead = $c.lead; builders = @() }
& $Snapshot -Data $data -Issues @() -Prs @() -Milestones @($c.milestones) `
    -Usage ([pscustomobject]@{}) -AllIssues @($c.issues) -PlanPath $Plan | ConvertTo-Json -Depth 6
"""


def snapshot(tmp_path, milestones, issues, lead=None):
    wrapper = tmp_path / "wrap.ps1"
    wrapper.write_text(WRAPPER)
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN)
    case = tmp_path / "case.json"
    lead = lead or {"state": "idle", "note": "", "runs": []}
    case.write_text(json.dumps({"milestones": milestones, "issues": issues, "lead": lead}))
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-File", str(wrapper), str(AGENTS / "status-snapshot.ps1")]
        + [str(plan), str(case)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    return json.loads(out.stdout)


def issue(number, phase, state):
    milestone = {"title": phase}
    return {"number": number, "title": "t", "state": state, "url": "u", "milestone": milestone}


@pwsh
def test_finished_phase_without_next_milestone_makes_next_plan_phase_current(tmp_path):
    snap = snapshot(
        tmp_path,
        [{"title": "Phase 1", "open_issues": 0, "closed_issues": 2}],
        [issue(1, "Phase 1", "CLOSED"), issue(2, "Phase 1", "CLOSED")],
    )
    assert [p["status"] for p in snap["phases"]] == ["done", "done", "current"]
    assert snap["phase"] == {"number": 2, "name": "Moonlight integration PR", "done": 0, "total": 0}


@pwsh
def test_open_milestone_still_decides_current_phase(tmp_path):
    snap = snapshot(
        tmp_path,
        [{"title": "Phase 1", "open_issues": 1, "closed_issues": 1}],
        [issue(1, "Phase 1", "CLOSED"), issue(2, "Phase 1", "OPEN")],
    )
    assert [p["status"] for p in snap["phases"]] == ["done", "current", "later"]
    assert snap["phase"]["number"] == 1 and snap["phase"]["total"] == 2


@pwsh
def test_stalled_lead_needs_you_and_shows_last_inbox_read(tmp_path):
    lead = {
        "state": "stalled",
        "note": "Not reading its inbox: 41 unread since 2026-12-03 21:34",
        "lastRead": "2026-12-02T16:39:12+01:00",
        "runs": [{"endedAt": "2026-11-25T10:00:00+01:00", "summary": "old"}],
    }
    agent = next(a for a in snapshot(tmp_path, [], [], lead)["agents"] if a["role"] == "lead")
    assert agent["state"] == "needs"
    assert agent["task"].startswith("Not reading its inbox: 41 unread")
    read = datetime.fromisoformat(agent["updated_at"])
    assert read == datetime.fromisoformat("2026-12-02T16:39:12+01:00")


def test_writer_reports_stalled_lead_from_unread_inbox():
    text = (AGENTS / "write-panel.ps1").read_text()
    assert '$leadState = "stalled"' in text
    assert "lastRead = " in text


def test_panel_switches_tab_on_hash_change():
    html = (AGENTS / "panel.html").read_text()
    assert 'window.addEventListener("hashchange", tabFromHash)' in html
