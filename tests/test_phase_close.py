import json
import os
import subprocess
import sys

import pytest
import yaml
from postman_helpers import PWSH, ROOT, board, edits

SCRIPT = ROOT / "scripts" / "ci" / "phase-close.py"
WORKFLOW = ROOT / ".github" / "workflows" / "phase-close.yml"
REPO = "Mascotte33/Moonlight-Control"
FAKE_GH = """#!{python}
import json, sys
from pathlib import Path

data = Path({data!r})
args = sys.argv[1:]
items = json.loads((data / "items.json").read_text())
if args[0] == "api":
    name = "pulls.json" if "/pulls?" in args[-1] else "items.json"
    rows = json.loads((data / name).read_text())
    print(json.dumps([rows[:1], rows[1:]]))
elif args[:2] == ["issue", "create"]:
    opts = dict(zip(args[2::2], args[3::2]))
    number = 900 + len(items)
    items.append({{"number": number, "title": opts["--title"], "state": "open",
                  "body": opts["--body"], "milestone": None}})
    (data / "items.json").write_text(json.dumps(items))
    with (data / "created.jsonl").open("a") as out:
        out.write(json.dumps(opts) + "\\n")
    print("https://example.test/issues/%d" % number)
else:
    sys.exit(1)
"""


def item(number, state="closed", phase=5, pr=False, title="work", body="", merged=True):
    out = {
        "number": number,
        "state": state,
        "title": title,
        "body": body,
        "milestone": {"title": f"Phase {phase}"} if phase else None,
    }
    if pr:
        out["pull_request"] = {"merged_at": "2026-12-12T00:00:00Z" if merged else None}
    return out


def open_pr(body="", branch="feature", title="work"):
    return {"number": 70, "title": title, "body": body, "head": {"ref": branch}}


def run(tmp_path, items, pulls=(), rows=(), lessons="# Lessons\n", times=1, broken=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable, data=str(tmp_path)))
    gh.chmod(0o755)
    (tmp_path / "items.json").write_text(json.dumps(items))
    (tmp_path / "pulls.json").write_text(json.dumps(list(pulls)))
    (tmp_path / "metrics.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "lessons.md").write_text(lessons)
    if broken:
        (tmp_path / broken).write_text("HTTP 502")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    env["GITHUB_REPOSITORY"] = REPO
    for _ in range(times):
        subprocess.run(  # noqa: S603 - this interpreter on a repo script
            [
                sys.executable,
                str(SCRIPT),
                str(tmp_path / "metrics.jsonl"),
                "--lessons",
                str(tmp_path / "lessons.md"),
            ],
            check=True,
            env=env,
        )
    created = tmp_path / "created.jsonl"
    return [json.loads(x) for x in created.read_text().splitlines()] if created.exists() else []


pytestmark = pytest.mark.skipif(os.name == "nt", reason="fake gh needs a shebang")


def test_open_milestone_issue_creates_nothing(tmp_path):
    assert run(tmp_path, [item(10), item(11, state="open")]) == []


def test_open_pr_in_the_milestone_creates_nothing(tmp_path):
    assert run(tmp_path, [item(10), item(12, state="open", pr=True)]) == []


@pytest.mark.parametrize(
    "pr",
    [
        open_pr(body="Refs #10"),
        open_pr(title="fix (#10)"),
        open_pr(branch="claude/issue-10"),
        open_pr(body=f"https://github.com/{REPO}/issues/10"),
        open_pr(body=f"Closes {REPO.lower()}#10"),
    ],
)
def test_open_pr_referencing_a_phase_issue_creates_nothing(tmp_path, pr):
    assert run(tmp_path, [item(10)], pulls=[pr]) == []


def test_complete_phase_creates_exactly_one_issue(tmp_path):
    pulls = [open_pr(body="Mascotte33/Moonlight#10 and #11")]
    [issue] = run(tmp_path, [item(10)], pulls=pulls)
    assert issue["--title"] == "Phase 5 close-out"
    assert issue["--label"] == "agent-ready"
    assert issue["--repo"] == REPO
    assert "--milestone" not in issue
    text = issue["--body"]
    for need in (
        "## Acceptance criteria",
        "## Files",
        "scripts/ci/phase.py",
        "scripts/ci/phase-report.py",
        "README.md has a Phase 5 section with cost and quality",
        "`docs/plan.md` has the Phase 5 rows",
        "`Phase 5 review` issue",
    ):
        assert need in text


def test_second_run_opens_no_duplicate(tmp_path):
    assert len(run(tmp_path, [item(10)], times=2)) == 1


@pytest.mark.parametrize("state", ["open", "closed"])
def test_existing_close_out_issue_is_not_duplicated(tmp_path, state):
    done = item(20, state=state, phase=None, title="Phase 5 close-out: phase label, report")
    assert run(tmp_path, [item(10), done]) == []


def test_phases_closed_by_hand_before_the_workflow_are_left_alone(tmp_path):
    assert run(tmp_path, [item(10, phase=3)]) == []


def test_body_lists_needs_retro_prs_without_lessons(tmp_path):
    items = [item(10), item(11), item(31, pr=True, phase=None, body="Closes #11")]
    rows = [
        {"pr": 30, "issue": 10, "phase": 4, "needs_retro": True},
        {"pr": 31, "issue": None, "phase": 4, "needs_retro": False},
        {"pr": 32, "issue": None, "phase": 5, "needs_retro": True},
        {"pr": 33, "issue": 10, "phase": 5, "needs_retro": True},
        {"pr": 34, "issue": 99, "phase": 4, "needs_retro": True},
        {"pr": 35, "issue": 10, "phase": 5, "needs_retro": False},
    ]
    lessons = "## 2026-12-11 — a (PR #33)\n- see #32\n## 2026-12-01 — b, Moonlight repo (PR #30)\n"
    [issue] = run(tmp_path, items, rows=rows, lessons=lessons)
    assert "without a lesson in docs/lessons.md: #30, #32." in issue["--body"]
    assert "no metrics row" not in issue["--body"]


def test_body_names_merged_prs_that_have_no_metrics_row_yet(tmp_path):
    items = [
        item(10),
        item(40, pr=True, phase=None, body="Closes #10"),
        item(41, pr=True, phase=None, body="Refs #10", merged=False),
    ]
    [issue] = run(tmp_path, items)
    assert "no metrics row yet, check them too: #40." in issue["--body"]


def test_bad_metrics_lines_and_rows_do_not_hide_the_good_ones(tmp_path):
    rows = [["not", "a", "dict"], "text", {"needs_retro": True}, {"pr": 30, "needs_retro": True}]
    rows.append({"pr": 32, "phase": 5, "needs_retro": True})
    [issue] = run(tmp_path, [item(10), item(30, pr=True)], rows=rows)
    assert "docs/lessons.md: #30, #32." in issue["--body"]


@pytest.mark.parametrize("broken", ["items.json", "pulls.json"])
def test_failed_gh_read_fails_the_run_and_creates_nothing(tmp_path, broken):
    with pytest.raises(subprocess.CalledProcessError):
        run(tmp_path, [item(10)], broken=broken)
    assert not (tmp_path / "created.jsonl").exists()


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
def test_board_sync_moves_the_close_out_issue_to_ready(tmp_path, stack):
    work = tmp_path / "close"
    work.mkdir()
    [issue] = run(work, [item(10)])
    sync_run, _, _, data, *_ = stack
    sync_run(
        board_json=board(),
        issues_all_json=json.dumps(
            [
                {
                    "number": 50,
                    "state": "OPEN",
                    "createdAt": "2026-12-12T00:00:00Z",
                    "labels": [{"name": issue["--label"]}],
                    "body": issue["--body"],
                    "url": "https://example.test/issues/50",
                }
            ]
        ),
    )
    assert "project item-add 1" in (data / "adds.txt").read_text()
    assert edits(data)[-1] == ("new-item", "o-Ready")


def test_workflow_runs_on_both_close_events_with_only_the_github_token():
    text = WORKFLOW.read_text()
    flow = yaml.safe_load(text)
    assert flow[True] == {"issues": {"types": ["closed"]}, "pull_request": {"types": ["closed"]}}
    assert flow["permissions"]["issues"] == "write"
    assert flow["concurrency"] == {"group": "phase-close", "cancel-in-progress": False}
    assert "secrets." not in text
    assert "ref: ${{ github.event.repository.default_branch }}" in text
    assert "python3 scripts/ci/phase-close.py /tmp/metrics.jsonl" in text
