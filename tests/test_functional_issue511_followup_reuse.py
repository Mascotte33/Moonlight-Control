import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from followup_github import FakeGitHub
from test_followup_issue import CLAUDE, CODE, HEAD, SAFETY, names, run, section, waiting

SCRIPT = Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
LAST_CODE = "`scripts/z.py:7`: the retry count is never logged"


@pytest.mark.parametrize(
    "item",
    [
        "`src/mlc/agent/estop.py:4`: **fixed**. The SIGTERM path never sends `X`.",
        "`src/mlc/agent/estop.py:4`: fixed. The KeyboardInterrupt exit skips the release.",
        "`src/mlc/agent/estop.py:4` release on stop: resolved. SIGTERM is untested.",
        "`firmware/x.ino:9` timeout: fixed. The estop path fails when the port is lost.",
    ],
)
def test_a_safety_remark_after_a_fixed_report_is_still_filed(monkeypatch, item):
    rows = run(monkeypatch, FakeGitHub([item]))
    assert [names(r) for r in rows] == [{"agent-ready", "safety-critical"}]
    assert f"- [ ] Fixed: {item}" in section(rows[0], "Acceptance criteria")


@pytest.mark.parametrize(
    "item",
    [
        "`scripts/a.py:3`: fixed. `scripts/b.py:9` cannot handle an empty list.",
        "`scripts/a.py:3`: fixed. The test doesn't cover the timeout.",
    ],
)
def test_an_open_remark_after_a_fixed_report_is_still_filed(monkeypatch, item):
    rows = run(monkeypatch, FakeGitHub([item]))
    assert len(rows) == 1
    assert f"- {item}" in rows[0]["body"]


@pytest.mark.parametrize(
    "item",
    [
        "1 (poll interval): still open, 2 (docs): fixed.",
        "1 (poll interval): not fixed; 2 (docs): fixed.",
        ", `scripts/a.py:3` still leaks the handle; `scripts/b.py:9`: fixed.",
        "2 (retry wait): fixed. The docstring now says 5 s, the code waits 10 s.",
    ],
)
def test_an_open_remark_beside_a_fixed_report_is_still_filed(monkeypatch, item):
    rows = run(monkeypatch, FakeGitHub([item]))
    assert len(rows) == 1
    assert f"- [ ] Fixed: {item}" in section(rows[0], "Acceptance criteria")


@pytest.mark.parametrize(
    "item",
    [
        "2 (error text): fixed. The error now includes the token.",
        "2 (default host): fixed. The template now says bind to every address.",
    ],
)
def test_a_new_safety_problem_in_a_fixed_report_is_still_filed(monkeypatch, item):
    rows = run(monkeypatch, FakeGitHub([item]))
    assert [names(r) for r in rows] == [{"agent-ready", "safety-critical"}]
    assert f"- [ ] Fixed: {item}" in section(rows[0], "Acceptance criteria")


DETAILED = [
    "`scripts/run.py:31`: the exit path skips the cleanup.\n   Keys stay held after estop.",
    "`scripts/run.py:31`: the exit path skips the cleanup.\n   Fix: release all keys first.",
    "`scripts/run.py:31`: the error text is too long.\n   - It also prints the token.",
]


@pytest.mark.parametrize("item", DETAILED)
def test_a_safety_term_below_the_first_line_is_filed_from_a_followup_fix(monkeypatch, item):
    github = FakeGitHub([CODE, item], branch="claude/issue-100")
    github.add(waiting(), "agent-ready", "in-progress")
    rows = run(monkeypatch, github)
    homes = [names(r) for r in rows if item.splitlines()[0] in r["body"]]
    assert homes == [{"agent-ready", "safety-critical"}]


@pytest.mark.parametrize("item", DETAILED)
def test_a_safety_term_below_the_first_line_never_enters_an_ordinary_issue(monkeypatch, item):
    github = FakeGitHub([item])
    plain = github.add(waiting(), "agent-ready")
    rows = run(monkeypatch, github)
    assert item.splitlines()[0] not in plain["body"]
    homes = [names(r) for r in rows if item.splitlines()[0] in r["body"]]
    assert homes == [{"agent-ready", "safety-critical"}]


def test_a_full_issue_is_skipped_and_a_failed_second_part_is_filed_later(monkeypatch):
    items = [f"remark {n} names no path" for n in range(10)]
    github = FakeGitHub(items)
    row = github.add(waiting([f"old {n}" for n in range(7)]), "agent-ready")
    github.refuse = {"create"}
    with pytest.raises(subprocess.CalledProcessError):
        run(monkeypatch, github)
    assert row["body"].count("] Fixed: ") == 8 and len(github.rows) == 1
    github.refuse = set()
    run(monkeypatch, github)
    boxes = [line for r in github.rows for line in r["body"].splitlines() if "] Fixed: " in line]
    assert [r["body"].count("] Fixed: ") for r in github.rows] == [8, 8, 1]
    assert sorted(b for b in boxes if "remark" in b) == [f"- [ ] Fixed: {i}" for i in items]


def test_a_mixed_batch_reaches_the_waiting_issue_of_each_class(monkeypatch):
    github = FakeGitHub([CODE, CLAUDE, SAFETY, LAST_CODE])
    plain = github.add(waiting(), "agent-ready")
    claude = github.add(waiting([".claude/agents/retro.md:1 old"], pr=6), "agent-ready")
    safe = github.add(waiting(pr=8), "agent-ready", "safety-critical")
    assert run(monkeypatch, github) == [plain, claude, safe]
    homes = {CODE: plain, LAST_CODE: plain, CLAUDE: claude, SAFETY: safe}
    for item, home in homes.items():
        assert [r for r in github.rows if f"- {item}" in r["body"]] == [home]


def test_the_oldest_waiting_issue_is_used_after_a_started_one(monkeypatch):
    github = FakeGitHub([CODE])
    github.add(waiting(), "agent-ready", "in-progress")
    second = github.add(waiting(pr=6), "agent-ready")
    third = github.add(waiting(pr=8), "agent-ready")
    github.rows.reverse()
    run(monkeypatch, github)
    assert CODE in second["body"] and CODE not in third["body"]
    assert len(github.rows) == 3


def test_a_failure_on_the_last_group_is_filed_by_the_next_run(monkeypatch):
    github = FakeGitHub([CODE, CLAUDE])
    row = github.add(waiting(), "agent-ready")
    github.refuse = {"create"}
    with pytest.raises(subprocess.CalledProcessError):
        run(monkeypatch, github)
    assert CODE in row["body"] and len(github.rows) == 1
    github.refuse = set()
    run(monkeypatch, github)
    assert row["body"].count(f"- [ ] Fixed: {CODE}") == 1
    assert len(github.rows) == 2 and CLAUDE in github.rows[1]["body"]


@pytest.mark.parametrize("missing", ["number", "state", "body", "labels"])
def test_a_listing_row_without_a_key_does_not_stop_the_filing(monkeypatch, missing):
    github = FakeGitHub([CODE])
    del github.add(waiting(), "agent-ready")[missing]
    rows = run(monkeypatch, github)
    assert len(rows) == 2 and CODE in rows[1]["body"]


GH_STUB = """
import json, sys
from pathlib import Path
data = Path(sys.argv[1])
argv = sys.argv[2:]
with (data / "calls.jsonl").open("a") as log:
    log.write(json.dumps(argv) + "\\n")
path = next(a for a in argv[1:] if not a.startswith("-"))
if "PATCH" in argv:
    sys.exit("gh: HTTP 502")
if path.endswith("/comments"):
    print((data / "comments.json").read_text())
elif "issues?" in path:
    print((data / "issues.json").read_text())
elif path.endswith("/labels"):
    print("[]")
elif "/pulls/" in path:
    print("{}")
else:
    print(json.dumps(json.loads((data / "issues.json").read_text())[0]))
"""


@pytest.mark.skipif(os.name == "nt", reason="the gh stub is a shell script")
def test_the_real_process_exits_non_zero_and_names_the_failed_extension(tmp_path):
    github = FakeGitHub([CODE])
    github.add(waiting(), "agent-ready")
    (tmp_path / "comments.json").write_text(json.dumps(github.comments))
    (tmp_path / "issues.json").write_text(json.dumps(github.rows))
    stub = tmp_path / "stub.py"
    stub.write_text(GH_STUB)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub}" "{tmp_path}" "$@"\n')
    gh.chmod(0o755)
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(SCRIPT), "7", HEAD],
        env={**os.environ, "PATH": f"{gh.parent}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1
    assert "followup-issue: 1 finding(s) not filed" in done.stderr
    assert "gh: HTTP 502" in done.stderr
    calls = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    [patch] = [c for c in calls if "PATCH" in c]
    assert f"- [ ] Fixed: {CODE}" in next(a for a in patch if a.startswith("body="))
