import json
import os
import shlex
import subprocess
import sys

import pytest
import yaml
from postman_helpers import PWSH, ROOT, board, edits

SCRIPT = ROOT / "scripts" / "ci" / "phase-close.py"
WORKFLOW = ROOT / ".github" / "workflows" / "phase-close.yml"
REPO = "Mascotte33/Moonlight-Control"
FAKE_GH = """#!{python}
import json, os, sys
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
                  "body": opts["--body"], "milestone": None,
                  "created_at": "2026-12-14T00:00:00Z"}})
    (data / "items.json").write_text(json.dumps(items))
    with (data / "created.jsonl").open("a") as out:
        out.write(json.dumps(opts) + "\\n")
    print("https://example.test/issues/%d" % number)
elif args[:2] == ["issue", "edit"]:
    with (data / "edited.jsonl").open("a") as out:
        out.write(json.dumps(args[2:]) + "\\n")
elif args[:2] == ["issue", "comment"] and not (data / "no-comments").exists():
    with (data / "comments.jsonl").open("a") as out:
        out.write(json.dumps(args[2:]) + "\\n")
elif args[:2] == ["pr", "create"] and not (data / "no-prs").exists():
    with (data / "prs.jsonl").open("a") as out:
        out.write(json.dumps(args[2:]) + "\\n")
    print("https://example.test/pull/77")
else:
    sys.stderr.buffer.write(b"GraphQL: not permitted to create pull requests \\xff\\n")
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        sys.stderr.write("%s=%s\\n" % (name, os.environ.get(name, "")))
    sys.exit(1)
"""


def item(number, state="closed", phase=5, pr=False, title="work", body="", merged=True):
    out = {
        "number": number,
        "state": state,
        "title": title,
        "body": body,
        "milestone": {"title": f"Phase {phase}"} if phase else None,
        "created_at": "2026-12-12T08:00:00Z",
    }
    if pr:
        out["pull_request"] = {"merged_at": "2026-12-12T00:00:00Z" if merged else None}
    return out


def open_pr(body="", branch="feature", title="work"):
    return {"number": 70, "title": title, "body": body, "head": {"ref": branch}}


def run(tmp_path, items, pulls=(), rows=(), lessons="# Lessons\n", times=1, broken=None, extra=()):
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
                *extra,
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
        "README.md is up to date before Phase 6 starts: a Phase 5 section",
        "status table and line",
        "`docs/plan.md` has the Phase 5 rows",
        "`Phase 5 review` issue",
    ):
        assert need in text


@pytest.mark.parametrize(
    ("phase", "created", "blocks"),
    [
        (5, "2026-12-13T00:00:00Z", True),
        (5, "2026-12-12T08:00:00Z", True),
        (5, "2026-12-11T00:00:00Z", False),
        (4, "2026-12-10T21:37:33Z", True),
        (4, "2026-12-10T14:00:00Z", False),
    ],
)
def test_open_issue_without_a_milestone_blocks_only_if_filed_during_the_phase(
    tmp_path, phase, created, blocks
):
    stray = member(11, created, state="open", phase=None)
    done = item(10, phase=phase)
    assert len(run(tmp_path, [done, stray])) == (0 if blocks else 1)


def test_held_close_out_names_the_holding_issues_in_the_log(tmp_path, capfd):
    strays = [member(n, "2026-12-13T00:00:00Z", state="open", phase=None) for n in (11, 12)]
    assert run(tmp_path, [item(10), *strays]) == []
    log = capfd.readouterr().err
    assert "Phase 5 close-out held by open issues without a milestone: #11, #12" in log


@pytest.mark.parametrize("extra", [{"state": "closed"}, {"pr": True, "state": "open"}])
def test_closed_issues_and_prs_without_a_milestone_do_not_block(tmp_path, extra):
    other = member(11, "2026-12-13T00:00:00Z", phase=None, **extra)
    assert len(run(tmp_path, [item(10), other])) == 1


def test_second_run_opens_no_duplicate(tmp_path):
    assert len(run(tmp_path, [item(10)], times=2)) == 1


@pytest.mark.parametrize("state", ["open", "closed"])
def test_existing_close_out_issue_is_not_duplicated(tmp_path, state):
    done = item(20, state=state, phase=None, title="Phase 5 close-out: phase label, report")
    assert run(tmp_path, [item(10), done]) == []


@pytest.mark.parametrize(
    ("key", "named"),
    [("state", "number=11 title='broken'"), ("number", "number=None title='broken'")],
)
def test_member_missing_a_key_counts_as_not_done_and_is_logged(tmp_path, capfd, key, named):
    broken = item(11, title="broken")
    del broken[key]
    assert run(tmp_path, [item(10), broken]) == []
    assert f"Skipped milestone member without state or number, so not done: {named}" in (
        capfd.readouterr().err
    )


def test_merged_pr_without_number_does_not_stop_another_phase(tmp_path):
    broken = item(40, pr=True, body="Closes #10")
    del broken["number"]
    [issue] = run(tmp_path, [broken, item(10, phase=6)])
    assert issue["--title"] == "Phase 6 close-out"


def test_phases_closed_by_hand_before_the_workflow_are_left_alone(tmp_path):
    assert run(tmp_path, [item(10, phase=3)]) == []


def test_body_lists_needs_retro_prs_without_lessons(tmp_path):
    items = [item(10), item(11), item(31, pr=True, phase=None, body="Closes #11")]
    rows = [
        {
            "pr": 30,
            "merged_at": "2026-12-11T10:00:00Z",
            "issue": 10,
            "phase": 4,
            "needs_retro": True,
        },
        {
            "pr": 31,
            "merged_at": "2026-12-11T10:00:00Z",
            "issue": None,
            "phase": 4,
            "needs_retro": False,
        },
        {
            "pr": 32,
            "merged_at": "2026-12-13T10:00:00Z",
            "issue": None,
            "phase": 5,
            "needs_retro": True,
        },
        {
            "pr": 33,
            "merged_at": "2026-12-13T10:00:00Z",
            "issue": 10,
            "phase": 5,
            "needs_retro": True,
        },
        {
            "pr": 34,
            "merged_at": "2026-12-11T10:00:00Z",
            "issue": 99,
            "phase": 4,
            "needs_retro": True,
        },
        {
            "pr": 35,
            "merged_at": "2026-12-13T10:00:00Z",
            "issue": 10,
            "phase": 5,
            "needs_retro": False,
        },
    ]
    lessons = "## 2026-12-11 — a (PR #33)\n- see #32\n## 2026-12-01 — b, Moonlight repo (PR #30)\n"
    [issue] = run(tmp_path, items, rows=rows, lessons=lessons)
    assert "without a lesson in docs/lessons.md: #30, #32." in issue["--body"]
    assert "no metrics row" not in issue["--body"]


def test_retro_list_ignores_a_stale_stored_phase(tmp_path):
    stamp = "2026-12-13T10:00:00Z"
    rows = [{"pr": 36, "phase": 4, "merged_at": stamp, "needs_retro": True}]
    [issue] = run(tmp_path, [item(10)], rows=rows)
    assert "docs/lessons.md: #36." in issue["--body"]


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
    rows.append({"pr": 32, "merged_at": "2026-12-13T10:00:00Z", "needs_retro": True})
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


def git(cwd, *args):
    done = subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        ["git", "-C", str(cwd), *args],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return done.stdout


def checkout(tmp_path):
    origin, root = tmp_path / "origin.git", tmp_path / "root"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(root))
    for name in ("README.md", "docs/plan.md", "scripts/ci/review-page.html"):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "base")
    git(root, "remote", "add", "origin", str(origin))
    return root, origin


def member(number, created, **extra):
    return {**item(number, **extra), "created_at": created}


def merged(pr, day, phase=4):
    return {
        "pr": pr,
        "issue": 10,
        "phase": phase,
        "merged_at": f"{day}T10:00:00Z",
        "first_pass_ci": True,
        "fix_rounds": 0,
        "blocking_findings": 0,
        "functional_fail": 0,
    }


def close_with_pr(tmp_path, items=None, rows=None, **options):
    root, origin = checkout(tmp_path)
    items = items or [
        member(10, "2026-12-12T08:00:00Z"),
        member(40, "2026-12-12T09:00:00Z", pr=True, body="Closes #10"),
    ]
    if rows is None:
        rows = [merged(39, "2026-12-11"), merged(40, "2026-12-13"), ["bad"], {"pr": 41}]
    created = run(tmp_path, items, rows=rows, extra=["--root", str(root)], **options)
    return root, origin, created


def test_report_pr_does_not_close_the_phase_while_the_readme_has_no_section(tmp_path):
    readme = tmp_path / "bare-readme.md"
    readme.write_text("# Project\n\n### Phase 55: other\n\nmentions ### Phase 5 inline\n")
    root, _ = checkout(tmp_path)
    items = [member(10, "2026-12-12T08:00:00Z")]
    extra = ["--root", str(root), "--readme", str(readme)]
    [issue] = run(tmp_path, items, rows=[merged(39, "2026-12-13")], extra=extra)
    assert "README.md is up to date before Phase 6 starts" in issue["--body"]
    [pr] = lines(tmp_path / "prs.jsonl")
    text = pr[pr.index("--body") + 1]
    assert "Refs #901" in text
    assert "Closes" not in text


def test_the_repo_readme_names_each_phase_once_in_the_status_table():
    status = (ROOT / "README.md").read_text().split("## Status", 1)[1].split("\n## ", 1)[0]
    numbers = [row.split("|")[1].strip() for row in status.splitlines() if row.startswith("| ")]
    assert numbers == ["#", "---", *map(str, range(11)), "End"]
    plan = (
        (ROOT / "docs" / "plan.md")
        .read_text(encoding="utf-8")
        .split("## Phases", 1)[1]
        .split("\n## ", 1)[0]
    )
    planned = [row.split("|")[1].strip() for row in plan.splitlines() if row.startswith("| ")]
    assert numbers[2:-1] == [number for number in planned if number.isdigit()]


def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_complete_phase_opens_the_report_pr_without_an_agent(tmp_path):
    agent = tmp_path / "bin" / "claude"
    agent.parent.mkdir()
    agent.write_text(f"#!/bin/sh\ntouch {tmp_path / 'agent-called'}\n")
    agent.chmod(0o755)
    root, origin, [issue] = close_with_pr(tmp_path)
    number = 902
    branch = f"claude/issue-{number}"
    assert "--label" not in issue
    assert "no builder is needed" in issue["--body"]
    base = git(root, "rev-parse", "HEAD").strip()
    changed = git(origin, "diff", "--name-only", base, branch).split()
    reports = {"README.md", "docs/experiment.json", "docs/report/quality.svg"}
    assert reports <= set(changed) <= reports | {"docs/report/cost.svg"}
    assert "| Phase 5 | 1 |" in git(origin, "show", f"{branch}:README.md")
    data = json.loads(git(origin, "show", f"{branch}:docs/experiment.json"))
    assert (data["phases"]["4"]["prs"], data["phases"]["5"]["prs"]) == (1, 1)
    [pr] = lines(tmp_path / "prs.jsonl")
    assert "--draft" in pr
    opts = dict(zip(pr[:-1], pr[1:], strict=False))
    assert opts["--head"] == branch
    assert opts["--label"] == "phase-close"
    assert opts["--repo"] == REPO
    assert f"Closes #{number}" in opts["--body"]
    assert not (tmp_path / "agent-called").exists()
    assert not (tmp_path / "edited.jsonl").exists()
    assert git(root, "status", "--porcelain") == ""
    assert len(git(root, "worktree", "list").splitlines()) == 1


def test_outstanding_retro_keeps_the_close_out_issue_open(tmp_path):
    rows = [{**merged(40, "2026-12-13"), "needs_retro": True}]
    _, _, [issue] = close_with_pr(tmp_path, rows=rows)
    assert "docs/lessons.md:\n  #40." in issue["--body"]
    [pr] = lines(tmp_path / "prs.jsonl")
    assert "Refs #902" in pr[-1]
    assert "Closes" not in pr[-1]


def test_phase_start_ignores_issues_filed_before_the_previous_phase(tmp_path):
    items = [
        member(9, "2026-11-25T08:00:00Z"),
        member(10, "2026-12-12T08:00:00Z"),
    ]
    rows = [merged(39, "2026-12-11"), merged(40, "2026-12-13")]
    _, origin, _ = close_with_pr(tmp_path, items=items, rows=rows)
    data = json.loads(git(origin, "show", "claude/issue-902:docs/experiment.json"))
    assert (data["phases"]["4"]["prs"], data["phases"]["5"]["prs"]) == (1, 1)


@pytest.mark.parametrize("failure", ["no-prs", "no-rows"])
def test_failed_pr_step_queues_a_builder_with_the_manual_checklist(tmp_path, failure):
    rows = None
    if failure == "no-prs":
        (tmp_path / "no-prs").touch()
    else:
        rows = []
    with pytest.raises(subprocess.CalledProcessError):
        close_with_pr(tmp_path, rows=rows)
    [edit] = lines(tmp_path / "edited.jsonl")
    assert edit[1:3] == ["--add-label", "agent-ready"]
    assert "scripts/ci/phase.py" in edit[-1]
    kept = git(tmp_path / "origin.git", "branch", "--list", "claude/*").split()
    assert kept == (["claude/issue-902"] if failure == "no-prs" else [])
    assert len(lines(tmp_path / "comments.jsonl")) == (failure == "no-prs")
    assert ("`claude/issue-902` is pushed" in edit[-1]) == (failure == "no-prs")


@pytest.mark.parametrize("variable", ["GH_TOKEN", "GITHUB_TOKEN"])
def test_failed_pr_create_shows_stderr_keeps_the_branch_and_comments_the_command(
    tmp_path, capfd, monkeypatch, variable
):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv(variable, "ghs_secretsecret")
    (tmp_path / "no-prs").touch()
    with pytest.raises(subprocess.CalledProcessError):
        close_with_pr(tmp_path)
    log = "".join(capfd.readouterr())
    assert "gh pr create failed: GraphQL: not permitted to create pull requests" in log
    assert f"{variable}=***" in log
    assert "ghs_secretsecret" not in log
    origin = tmp_path / "origin.git"
    assert "| Phase 5 | 1 |" in git(origin, "show", "claude/issue-902:README.md")
    [comment] = lines(tmp_path / "comments.jsonl")
    assert comment[:3] == ["902", "--repo", REPO]
    assert "`claude/issue-902`" in comment[-1]
    command = shlex.split(comment[-1].split("```")[1])
    assert command[:3] == ["gh", "pr", "create"]
    opts = dict(zip(command[3:], command[4:], strict=False))
    assert opts["--head"] == "claude/issue-902"
    assert opts["--repo"] == REPO
    assert opts["--label"] == "phase-close"
    assert "Closes #902" in opts["--body"]
    assert "--draft" in command
    assert "ghs_secretsecret" not in comment[-1]


def test_second_run_with_the_kept_branch_creates_nothing_new(tmp_path):
    (tmp_path / "no-prs").touch()
    with pytest.raises(subprocess.CalledProcessError):
        close_with_pr(tmp_path)
    (tmp_path / "no-prs").unlink()
    items = json.loads((tmp_path / "items.json").read_text())
    extra = ["--root", str(tmp_path / "root")]
    created = run(tmp_path, items, rows=[merged(40, "2026-12-13")], extra=extra)
    assert len(created) == 1
    assert not (tmp_path / "prs.jsonl").exists()
    assert len(lines(tmp_path / "comments.jsonl")) == 1
    assert git(tmp_path / "origin.git", "branch", "--list", "claude/*").split() == [
        "claude/issue-902"
    ]


def test_failed_comment_still_queues_a_builder_and_fails_the_run(tmp_path, capfd):
    (tmp_path / "no-prs").touch()
    (tmp_path / "no-comments").touch()
    with pytest.raises(subprocess.CalledProcessError):
        close_with_pr(tmp_path)
    log = capfd.readouterr().err
    assert "gh pr create failed: GraphQL" in log
    assert "gh issue comment failed: GraphQL" in log
    [edit] = lines(tmp_path / "edited.jsonl")
    assert edit[1:3] == ["--add-label", "agent-ready"]
    assert "`claude/issue-902` is pushed" in edit[-1]
    assert "## Acceptance criteria" in edit[-1]


READY = ROOT / "scripts" / "agents" / "ready-close-out.ps1"
DRAFT = {"isDraft": True, "headRefName": "claude/issue-902", "url": "https://example.test/pull/77"}


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("gh_exit", [0, 1])
def test_postman_marks_only_close_out_drafts_ready(tmp_path, gh_exit):
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path / "calls"}\nexit {gh_exit}\n')
    gh.chmod(0o755)
    label = {"labels": [{"name": "phase-close"}]}
    prs = [
        {**DRAFT, **label, "number": 1},
        {**DRAFT, "number": 2, "labels": []},
        {**DRAFT, **label, "number": 3, "isDraft": False},
        {**DRAFT, **label, "number": 4, "headRefName": "feature"},
        {**DRAFT, "number": 5, "labels": [*label["labels"], {"name": "needs-human"}]},
    ]
    (tmp_path / "prs.json").write_text(json.dumps(prs))
    command = (
        f"$prs = @(Get-Content -Raw '{tmp_path / 'prs.json'}' | ConvertFrom-Json | % {{ $_ }}); "
        "$db = [pscustomobject]@{}; $send = { Add-Content "
        f"'{tmp_path / 'sent'}' ($args -join '|') }}; "
        f"1..2 | % {{ & '{READY}' -Db $db -Prs $prs -Send $send }}"
    )
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    subprocess.run([PWSH, "-NoProfile", "-Command", command], check=True, env=env)  # noqa: S603
    assert (tmp_path / "calls").read_text().splitlines() == ["pr ready 1"] * 2
    sent = (tmp_path / "sent").read_text().splitlines() if gh_exit else []
    assert len(sent) == gh_exit
    assert (tmp_path / "sent").exists() == bool(gh_exit)


def test_postman_runs_the_ready_step_and_the_workflow_can_open_the_pr():
    postman = (ROOT / "scripts" / "agents" / "postman.ps1").read_text()
    assert '"ready-close-out.ps1") -Db $db -Prs $prs' in postman
    text = WORKFLOW.read_text()
    flow = yaml.safe_load(text)
    assert flow["permissions"]["contents"] == "write"
    assert flow["permissions"]["pull-requests"] == "write"
    assert "phase-close.py /tmp/metrics.jsonl --root ." in text
    labels = (ROOT / ".github" / "workflows" / "labels.yml").read_text()
    assert "gh label create phase-close " in labels
