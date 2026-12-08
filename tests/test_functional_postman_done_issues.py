import json

import pytest
from postman_helpers import PWSH, pr

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def merged_pr(branch="claude/issue-13", merged_at="2026-12-08T10:00:00Z"):
    return {"number": 15, "merged_at": merged_at, "head": {"ref": branch}}


def released(data):
    f = data / "released.txt"
    return f.read_text().split() if f.exists() else []


def draft():
    p = pr(checks=None)
    p["isDraft"] = True
    return p


@pytest.mark.parametrize("prs", [[], [draft()]], ids=["no-pr", "draft-pr"])
def test_closed_issue_is_not_stalled_and_loses_in_progress(stack, prs):
    run, _, inbox, data, *_ = stack
    (data / "issue.json").write_text('{"state": "closed"}')
    run(prs, exits_txt="13 0\n")
    assert inbox() == []
    assert released(data) == ["13"]


@pytest.mark.parametrize("branch", ["claude/issue-13", "claude/issue-13-retry"])
def test_open_issue_with_a_merged_pr_is_not_stalled_and_loses_in_progress(stack, branch):
    run, _, inbox, data, *_ = stack
    (data / "closed-prs.json").write_text(json.dumps([merged_pr(branch)]))
    run([], exits_txt="13 0\n")
    assert inbox() == []
    assert released(data) == ["13"]


@pytest.mark.parametrize(
    "closed",
    [merged_pr(merged_at=None), merged_pr("claude/issue-130")],
    ids=["closed-unmerged", "other-issue"],
)
def test_open_issue_without_its_own_merged_pr_stays_stalled(stack, closed):
    run, _, inbox, data, *_ = stack
    (data / "closed-prs.json").write_text(json.dumps([closed]))
    run([], exits_txt="13 0\n")
    assert inbox() == ["postman | issue #13 | STALLED | builder exited without a PR |"]
    assert "13" not in released(data)


@pytest.mark.parametrize(
    ("state", "closed"),
    [("closed", []), ("open", [merged_pr()])],
    ids=["closed-issue", "merged-pr"],
)
def test_finished_issue_loses_in_progress_without_a_builder_exit(stack, state, closed):
    run, _, inbox, data, *_ = stack
    (data / "in-progress.json").write_text(json.dumps([{"number": 13, "state": state}]))
    (data / "closed-prs.json").write_text(json.dumps(closed))
    run([])
    assert inbox() == []
    assert released(data) == ["13"]


def test_unfinished_and_pull_request_rows_keep_in_progress(stack):
    run, _, _, data, *_ = stack
    rows = [
        {"number": 13, "state": "open"},
        {"number": 15, "state": "closed", "pull_request": {}},
    ]
    (data / "in-progress.json").write_text(json.dumps(rows))
    run([])
    assert released(data) == []


@pytest.mark.parametrize("broken", ["issue.json", "closed-prs.json", "in-progress.json"])
def test_unreadable_github_delays_the_report_instead_of_guessing(stack, broken):
    run, _, inbox, data, *_ = stack
    good = (data / broken).read_text()
    (data / broken).unlink()
    run([], exits_txt="13 0\n")
    assert inbox() == []
    (data / broken).write_text(good)
    run([])
    run([])
    assert inbox() == ["postman | issue #13 | STALLED | builder exited without a PR |"]
