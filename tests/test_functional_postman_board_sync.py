import importlib.util
import json
import subprocess

import pytest
from postman_helpers import (
    AGENTS,
    PWSH,
    SYNC_BODY,
    board,
    board_with_labels,
    edits,
    issue,
    pr,
    sync,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


BUSY = "98\n99\n"


@pytest.mark.parametrize(
    ("status", "state", "labels", "prs", "expected"),
    [
        ("In progress", "CLOSED", (), None, "o-Done"),
        ("Review", "CLOSED", (), None, "o-Done"),
        ("Backlog", "CLOSED", (), None, "o-Done"),
        ("Ready", "OPEN", ("blocked",), None, "o-Backlog"),
        ("In progress", "OPEN", ("blocked",), None, "o-Backlog"),
        ("In progress", "OPEN", ("split",), None, "o-Backlog"),
        ("Ready", "OPEN", ("needs-human",), None, "o-Backlog"),
        ("In progress", "OPEN", (), [pr(number=5, branch="claude/issue-31")], "o-Review"),
        ("Review", "OPEN", (), None, "o-Inprogress"),
        (
            "Review",
            "OPEN",
            (),
            [dict(pr(number=5, branch="claude/issue-31"), isDraft=True)],
            "o-Inprogress",
        ),
        ("", "OPEN", (), None, "o-Backlog"),
    ],
)
def test_board_sync_rule_table(stack, status, state, labels, prs, expected):
    out = sync(stack, status, [issue(31, state, labels)], prs)
    assert out == [("item-31", expected)]


@pytest.mark.parametrize(
    ("status", "labels", "prs", "running"),
    [
        ("Done", (), None, ""),
        ("In progress", ("blocked",), None, "31\n"),
        ("In progress", (), None, ""),
        ("Review", (), [pr(number=5, branch="claude/issue-31")], ""),
        ("Review", ("needs-human",), None, ""),
        ("Backlog", (), None, ""),
    ],
)
def test_board_sync_leaves_correct_items_alone(stack, status, labels, prs, running):
    state = "CLOSED" if status == "Done" else "OPEN"
    assert sync(stack, status, [issue(31, state, labels)], prs, running) == []


def test_board_sync_never_moves_done_back_out(stack):
    assert sync(stack, "Done", [issue(31, "OPEN")]) == []


def test_board_sync_promotes_oldest_agent_ready_up_to_three(stack):
    run, _, _, data, *_ = stack
    issues = [
        issue(n, labels=("agent-ready",), created=f"2026-11-0{n - 30}T00:00:00Z")
        for n in (35, 34, 33, 32, 31)
    ]
    run(
        board_json=board(*[(n, "Backlog", SYNC_BODY) for n in (31, 32, 33, 34, 35)]),
        issues_all_json=json.dumps(issues),
    )
    assert [e for e in edits(data) if e[1] == "o-Ready"] == [
        ("item-31", "o-Ready"),
        ("item-32", "o-Ready"),
        ("item-33", "o-Ready"),
    ]


def test_board_sync_counts_existing_ready_against_the_limit(stack):
    run, _, _, data, *_ = stack
    run(
        running_txt=BUSY,
        board_json=board(
            (31, "Ready", SYNC_BODY),
            (32, "Ready", SYNC_BODY),
            (33, "Backlog", SYNC_BODY),
            (34, "Backlog", SYNC_BODY),
        ),
        issues_all_json=json.dumps([issue(n, labels=("agent-ready",)) for n in (31, 32, 33, 34)]),
    )
    assert edits(data) == [("item-33", "o-Ready")]


@pytest.mark.parametrize(
    ("labels", "body"),
    [
        (("agent-ready", "machine"), SYNC_BODY),
        (("agent-ready", "blocked"), SYNC_BODY),
        (("agent-ready", "needs-human"), SYNC_BODY),
        ((), SYNC_BODY),
        (("agent-ready",), "## Acceptance criteria\n- x, a test\n"),
        (("agent-ready",), "## Files\n- a.py\nA test.\n"),
        (("agent-ready",), "## Acceptance criteria\n- x\n\n## Files\n- a.py\n"),
    ],
)
def test_board_sync_does_not_promote_ineligible_issues(stack, labels, body):
    run, _, _, data, *_ = stack
    run(
        board_json=board((31, "Backlog", body)),
        issues_all_json=json.dumps([issue(31, labels=labels, body=body)]),
    )
    assert not [e for e in edits(data) if e[1] == "o-Ready"]


def test_board_sync_is_idempotent(stack):
    run, _, _, data, *_ = stack
    issues = [issue(31, "CLOSED"), issue(32, labels=("agent-ready",))]
    files = dict(
        board_json=board((31, "In progress", SYNC_BODY), (32, "Backlog", SYNC_BODY)),
        issues_all_json=json.dumps(issues),
    )
    run(running_txt=BUSY, **files)
    first = edits(data)
    assert ("item-31", "o-Done") in first and ("item-32", "o-Ready") in first
    run(
        running_txt=BUSY,
        **dict(files, board_json=board((31, "Done", SYNC_BODY), (32, "Ready", SYNC_BODY))),
    )
    assert edits(data) == first


def test_board_sync_adds_an_issue_missing_from_the_board_to_backlog(stack):
    run, _, _, data, *_ = stack
    run(issues_all_json=json.dumps([issue(40)]))
    assert "--url https://example.test/issues/40" in (data / "adds.txt").read_text()
    assert edits(data) == [("new-item", "o-Backlog")]


def test_board_sync_ignores_closed_issues_missing_from_the_board(stack):
    run, _, _, data, *_ = stack
    run(issues_all_json=json.dumps([issue(40, "CLOSED")]))
    assert not (data / "adds.txt").exists() and edits(data) == []


def test_board_sync_failing_gh_changes_nothing_and_reports_once(stack):
    run, _, inbox, data, *_ = stack
    (data / "sync-down").write_text("")
    files = dict(
        board_json=board((31, "In progress", SYNC_BODY)),
        issues_all_json=json.dumps([issue(31, "CLOSED")]),
    )
    run(**files)
    run(**files)
    assert edits(data) == []
    assert sum("postman | board | FAILED" in m for m in inbox()) == 1
    (data / "sync-down").unlink()
    run(**files)
    assert edits(data) == [("item-31", "o-Done")]
    (data / "sync-down").write_text("")
    run(**files)
    assert sum("postman | board | FAILED" in m for m in inbox()) == 2


def test_board_sync_failed_add_changes_nothing(stack):
    run, _, inbox, data, *_ = stack
    (data / "add-down").write_text("")
    run(issues_all_json=json.dumps([issue(40)]))
    assert edits(data) == []
    assert any("postman | board | FAILED" in m for m in inbox())


def test_done_items_older_than_24_hours_leave_the_panel():
    def done(n, closed):
        node = item_for_panel(n)
        node["content"]["closedAt"] = closed
        return node

    nodes = [done(1, "2026-11-29T11:59:00Z"), done(2, "2026-11-29T12:01:00Z"), done(3, None)]
    payload = {
        "data": {"node": {"field": {"options": [{"name": "Done"}]}, "items": {"nodes": nodes}}}
    }
    raw = json.dumps(payload).replace("'", "''")
    out = run_snapshot(raw)
    assert [i["number"] for c in out["columns"] for i in c["items"]] == [2, 3]


def item_for_panel(n):
    return {
        "status": {"name": "Done"},
        "content": {"number": n, "title": f"t{n}", "url": "https://x", "labels": {"nodes": []}},
    }


def run_snapshot(raw):
    path = AGENTS / "board-snapshot.ps1"
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            PWSH,
            "-NoProfile",
            "-Command",
            f"& '{path}' -Json '{raw}' -Now '2026-11-30T12:00:00Z'"
            " | ConvertTo-Json -Depth 6 -Compress",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_board_sync_stops_when_a_list_reaches_its_limit(stack):
    run, _, inbox, data, *_ = stack
    rows = [(n, "In progress", SYNC_BODY) for n in range(1, 1001)]
    run(board_json=board(*rows), issues_all_json=json.dumps([issue(1)]))
    assert edits(data) == []
    assert any("postman | board | FAILED" in m for m in inbox())


def test_board_sync_keeps_review_when_the_pr_list_may_be_truncated(stack):
    run, _, _, data, *_ = stack
    prs = [pr(number=100 + n, branch=f"claude/issue-{900 + n}") for n in range(2)]
    run(
        prs,
        extra=("-PrListLimit", "2"),
        board_json=board_with_labels([(31, "Review", SYNC_BODY)], [issue(31)]),
        issues_all_json=json.dumps([issue(31)]),
    )
    assert edits(data) == []


def test_board_sync_keeps_a_reopened_done_issue_in_done(stack):
    assert sync(stack, "Done", [issue(31, "OPEN", ("blocked",))]) == []


def test_polling_run_calls_no_graphql_backed_gh_subcommand(stack):
    run, _, _, data, *_ = stack
    run(
        [pr(review="APPROVE", test="PASS"), pr(number=16, head="bbb", branch="claude/issue-14")],
        issues_all_json=json.dumps([issue(31)]),
        view_json="",
    )
    assert not (data / "graphql.txt").exists()
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert (data / "deleted.txt").read_text().split() == ["claude/issue-13"]


def test_failed_merge_does_not_delete_the_branch(stack):
    run, _, _, data, *_ = stack
    (data / "merge-fails").write_text("")
    run([pr(review="APPROVE", test="PASS")])
    assert not (data / "deleted.txt").exists()


def test_pr_listing_failure_stops_the_run_without_messages(stack):
    run, started, inbox, data, *_ = stack
    (data / "gh-down").write_text("")
    run([pr(review="APPROVE", test="PASS")], code=1)
    assert not (data / "merged.txt").exists()
    assert started() == [] and inbox() == []


def test_board_sync_runs_only_when_state_changed(stack):
    run, _, _, data, *_ = stack
    board = board_with_labels([(31, "In progress", SYNC_BODY)], [issue(31, "CLOSED")])
    files = {"board_json": board, "issues_all_json": json.dumps([issue(31, "CLOSED")])}
    run([], **files)
    assert len(edits(data)) == 1
    polls = len((data / "board-polls.txt").read_text().split())
    run([], **files)
    run([], **files)
    assert len(edits(data)) == 1
    assert len((data / "board-polls.txt").read_text().split()) == polls
    files["issues_all_json"] = json.dumps([issue(31, "CLOSED", ("note",))])
    run([], **files)
    assert len(edits(data)) == 2


def test_board_sync_retries_after_a_failed_sync_even_if_nothing_changed(stack):
    run, _, _, data, *_ = stack
    board = board_with_labels([(31, "In progress", SYNC_BODY)], [issue(31, "CLOSED")])
    files = {"board_json": board, "issues_all_json": json.dumps([issue(31, "CLOSED")])}
    (data / "edit-down").write_text("")
    run([], **files)
    assert edits(data) == []
    (data / "edit-down").unlink()
    run([], **files)
    assert len(edits(data)) == 1


@pytest.mark.parametrize(
    "items",
    [
        ["`scripts/agents/wait-inbox.ps1:36`: the pause re-check is not covered"],
        ["the wording is unclear"],
        [f"scripts/agents/f{n}.ps1:1 x" for n in range(12)],
        ["scripts/a.py:1 x", "infra/ansible/roles/base/tasks/main.yml:2 y"],
    ],
)
def test_board_sync_promotes_a_generated_followup_issue(stack, items):
    spec = importlib.util.spec_from_file_location("followup_body", AGENTS / "followup-issue.py")
    followup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(followup)
    bodies = [followup.issue_body("Findings.", group, "m") for group in followup.split(items)]
    run, _, _, data, *_ = stack
    for body in bodies:
        run(
            board_json=board((31, "Backlog", body)),
            issues_all_json=json.dumps([issue(31, labels=("agent-ready",), body=body)]),
        )
        assert ("item-31", "o-Ready") in edits(data)
        (data / "edits.txt").unlink(missing_ok=True)


def test_board_sync_promotes_the_ordinary_part_of_a_mixed_followup(stack):
    spec = importlib.util.spec_from_file_location("followup_mixed", AGENTS / "followup-issue.py")
    followup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(followup)
    items = ["scripts/a.py:1 x", ".claude/agents/lead.md:5 stale", "scripts/b.py:2 y"]
    ordinary, claude = (followup.issue_body("Findings.", g, "m") for g in followup.split(items))
    run, _, _, data, *_ = stack
    run(
        board_json=board((31, "Backlog", claude), (32, "Backlog", ordinary)),
        issues_all_json=json.dumps(
            [
                issue(31, labels=("agent-ready",), body=claude),
                issue(32, labels=("agent-ready",), body=ordinary),
            ]
        ),
    )
    assert edits(data) == [("item-32", "o-Ready")]
