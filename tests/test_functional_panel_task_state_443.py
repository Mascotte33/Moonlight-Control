import json
import os
import shutil
import subprocess

import pytest
from playwright.sync_api import sync_playwright
from test_panel_stale import AGENTS, FIXTURES, env, run_writer, status  # noqa: F401 - env fixture

pytestmark = pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")

ORIGIN = "http://panel.test"

WRAPPER = r"""
param($Snapshot, $Plan, $Rows)
function gh { "[]" }
function Get-ScheduledTaskInfo { $null }
$in = Get-Content $Rows -Raw | ConvertFrom-Json
$data = [pscustomobject]@{ lead = [pscustomobject]@{ runs = @() }; builders = @() }
& $Snapshot -Data $data -Issues $in.issues -Prs $in.prs -Milestones @() `
    -Usage ([pscustomobject]@{}) -AllIssues $in.all -PlanPath $Plan |
    ConvertTo-Json -Depth 8 -Compress
"""


def task(number, state="open"):
    return {
        "number": number,
        "title": f"t{number}",
        "html_url": f"https://x/issues/{number}",
        "state": state,
        "milestone": {"title": "Phase 1"},
    }


def open_issue(number, *labels):
    return {
        "number": number,
        "title": f"t{number}",
        "html_url": f"https://x/issues/{number}",
        "labels": [{"name": name} for name in labels],
    }


def pull(number, ref):
    return {
        "number": number,
        "title": "p",
        "draft": True,
        "head": {"ref": ref, "sha": "abc"},
        "updated_at": "2026-12-29T10:00:00Z",
        "labels": [],
        "html_url": f"https://x/pull/{number}",
    }


def states(snapshot):
    phases = snapshot["phases"]
    phase = phases[0] if isinstance(phases, list) else phases
    return {t["number"]: t["state"] for t in phase["tasks"]}


def snapshot_of(tmp_path, issues, prs, all_issues):
    (tmp_path / "wrap.ps1").write_text(WRAPPER)
    (tmp_path / "plan.md").write_text("| 1 | Machine hardening |\n")
    (tmp_path / "rows.json").write_text(
        json.dumps({"issues": issues, "prs": prs, "all": all_issues})
    )
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [
            shutil.which("pwsh"),
            "-NoProfile",
            "-File",
            str(tmp_path / "wrap.ps1"),
            str(AGENTS / "status-snapshot.ps1"),
            str(tmp_path / "plan.md"),
            str(tmp_path / "rows.json"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    return json.loads(out.stdout)


def row(number, state="OPEN"):
    return {**task(number), "state": state, "url": f"https://x/issues/{number}"}


def test_blocked_wins_closed_wins_and_only_the_exact_branch_counts(tmp_path):
    snapshot = snapshot_of(
        tmp_path,
        [open_issue(2, "in-progress", "blocked"), open_issue(3, "blocked")],
        [
            {"number": 20, "headRefName": "claude/issue-10", "labels": []},
            {"number": 21, "headRefName": "feature/issue-4", "labels": []},
            {"number": 22, "headRefName": "claude/issue-3", "labels": []},
        ],
        [row(1), row(2), row(3), row(4), row(10), row(11, "CLOSED")],
    )
    assert states(snapshot) == {
        1: "not started",
        2: "blocked",
        3: "blocked",
        4: "not started",
        10: "in progress",
        11: "done",
    }


def test_damaged_rows_do_not_drop_the_other_tasks(tmp_path):
    snapshot = snapshot_of(
        tmp_path,
        [open_issue(1, "blocked"), "junk", {"number": 2}],
        [{"number": 20, "headRefName": "claude/issue-3", "labels": []}, {"number": 21}],
        [row(1), row(2), row(3), "junk", {"number": 4, "milestone": {"title": "Phase 1"}}],
    )
    assert states(snapshot) == {1: "blocked", 2: "not started", 3: "in progress", 4: "not started"}


def show_panel(snapshot, width):
    html = (AGENTS / "panel.html").read_text(encoding="utf-8")

    def serve(route):
        url = route.request.url
        if url.startswith(f"{ORIGIN}/status.json"):
            route.fulfill(json=snapshot)
        elif url.startswith(f"{ORIGIN}/panel.html"):
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        else:
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.route("**/*", serve)
        page.goto(f"{ORIGIN}/panel.html")
        page.locator(".rm-task").first.wait_for()
        seen = page.eval_on_selector_all(
            ".rm-task",
            """els => els.map(a => ({
                title: a.title,
                word: (a.querySelector(".rm-state") || {}).textContent || "",
                tick: a.querySelector(".rm-box").textContent,
                fill: getComputedStyle(a.querySelector(".rm-box")).backgroundColor,
            }))""",
        )
        browser.close()
    return seen


def test_real_writer_output_reaches_the_page(env):  # noqa: F811 - pytest fixture
    environ, stub, state = env
    fixtures = {
        "issues_open": [[open_issue(2, "in-progress"), open_issue(3, "blocked"), open_issue(4)]],
        "issues_all": [[task(1, "closed"), task(2), task(3), task(4), task(5)]],
        "pulls_open": [[pull(8, "claude/issue-5")]],
        "milestones": FIXTURES["milestones"],
    }
    for name, payload in fixtures.items():
        (stub / f"{name}.json").write_text(json.dumps(payload))
    run_writer(environ)

    seen = show_panel(status(state), 1200)

    assert [t["title"] for t in seen] == [
        "#1 t1 (done)",
        "#2 t2 (in progress)",
        "#3 t3 (blocked)",
        "#4 t4 (not started)",
        "#5 t5 (in progress)",
    ]
    assert [t["word"] for t in seen] == ["", "in progress", "blocked", "not started", "in progress"]
    assert [t["tick"] for t in seen] == ["✓", "", "", "", ""]
    done, doing, blocked, idle, pr_only = [t["fill"] for t in seen]
    assert len({done, doing, blocked, idle}) == 4
    assert pr_only == doing


def test_snapshot_written_before_this_change_still_renders():
    old = [{"number": n, "title": "t", "url": "https://x", "done": n == 1} for n in (1, 2)]
    phase = {"number": 1, "name": "One", "status": "current", "tokens": 0, "tasks": old}

    seen = show_panel({"phases": [phase]}, 390)

    assert [t["title"] for t in seen] == ["#1 t (done)", "#2 t (not started)"]
    assert [t["word"] for t in seen] == ["", "not started"]
    assert [t["tick"] for t in seen] == ["✓", ""]


def test_labels_of_a_task_missing_from_the_open_page_reach_the_page(env):  # noqa: F811
    environ, stub, state = env
    everything = [task(n) for n in (1, 2, 3)]
    everything[0]["labels"] = [{"name": "blocked"}]
    everything[1]["labels"] = [{"name": "in-progress"}]
    everything[2]["labels"] = []
    fixtures = {
        "issues_open": [[]],
        "issues_all": [everything],
        "pulls_open": [[]],
        "milestones": FIXTURES["milestones"],
    }
    for name, payload in fixtures.items():
        (stub / f"{name}.json").write_text(json.dumps(payload))
    run_writer(environ)

    seen = {t["number"]: t["state"] for p in status(state)["phases"] for t in p["tasks"]}
    assert seen == {1: "blocked", 2: "in progress", 3: "not started"}


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("claude/issue-6", "in progress"),
        ("claude/issue-6-fix", "in progress"),
        ("claude/issue-6_v2", "in progress"),
        ("claude/issue-60", "not started"),
        ("claude/issue-16", "not started"),
        ("old/claude/issue-6", "not started"),
    ],
)
def test_suffixed_branch_counts_without_matching_another_number(tmp_path, ref, expected):
    snapshot = snapshot_of(
        tmp_path, [], [{"number": 20, "headRefName": ref, "labels": []}], [row(6)]
    )

    assert states(snapshot) == {6: expected}
