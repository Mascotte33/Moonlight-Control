import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
from followup_github import FakeGitHub
from followup_rest import body_of, created, kind, labels_of

SPEC = importlib.util.spec_from_file_location(
    "followup_issue", Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
)
followup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(followup)

HEAD = "a" * 40
REVIEW = f"""REVIEW: APPROVE
<!-- reviewed-sha: {HEAD} -->

BLOCKING
- none

NON-BLOCKING
1. scripts/x.py:3 import cycle, move the helper
2. tests/y.py:9 name the fixture
"""


def comment(body, login="github-actions[bot]", at="2026-12-19T10:00:00Z"):
    return {"body": body, "user": {"login": login}, "created_at": at}


def test_items_listed_under_non_blocking_header():
    assert followup.non_blocking_items(REVIEW) == [
        "scripts/x.py:3 import cycle, move the helper",
        "tests/y.py:9 name the fixture",
    ]


def test_inline_items_and_none_are_handled():
    assert followup.non_blocking_items("REVIEW: APPROVE\nNON-BLOCKING: rename x") == ["rename x"]
    assert followup.non_blocking_items("REVIEW: APPROVE\nNON-BLOCKING: none") == []
    assert followup.non_blocking_items("NON-BLOCKING\n- none\n") == []


def test_blocking_items_are_never_listed():
    assert followup.non_blocking_items("BLOCKING\n1. a bug\n") == []


def test_review_body_needs_trusted_author_and_head_sha():
    assert followup.review_body([comment(REVIEW)], HEAD) == REVIEW
    assert followup.review_body([comment(REVIEW, login="someone")], HEAD) is None
    assert followup.review_body([comment(REVIEW)], "b" * 40) is None


def test_issue_opened_once_with_agent_ready(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return "[" + json.dumps(comment(REVIEW)) + "]"
        if kind(argv) == "list":
            assert "--paginate" in argv
            assert "state=all" in argv[-1]
            assert "search" not in argv[-1]
            return json.dumps([{"body": None}] + [{"body": body_of(c)} for c in created(calls)])
        return ""

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    followup.main("7", HEAD)
    [issue] = created(calls)
    assert "agent-ready" in labels_of(issue)
    assert "scripts/x.py:3" in body_of(issue)


def test_no_issue_without_non_blocking_items(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        return "[" + json.dumps(comment(f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->")) + "]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    assert not created(calls)


def test_dash_and_paren_inline_shapes():
    assert followup.non_blocking_items("1. **NON-BLOCKING** \u2014 a.py:1 rename") == [
        "a.py:1 rename"
    ]
    assert followup.non_blocking_items("- **NON-BLOCKING** (a.py:1): rename") == [
        "(a.py:1): rename"
    ]


def test_trailing_checklist_after_blank_line_is_not_collected():
    body = "NON-BLOCKING\n1. a.py:1 rename\n\nChecks\n1. Safety: pass\n"
    assert followup.non_blocking_items(body) == ["a.py:1 rename"]


def test_safety_critical_label_added_for_safety_paths(monkeypatch):
    calls = []
    review = f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->\nNON-BLOCKING: firmware/x.c:3 fix"

    def fake_gh(*argv):
        calls.append(argv)
        return json.dumps([comment(review)]) if kind(argv) == "comments" else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    assert labels_of(created(calls)[0]) == ["agent-ready", "safety-critical"]


def test_backtick_after_bold_label_is_collected():
    line = "1. **NON-BLOCKING** `scripts/agents/postman.ps1:51`: the result is dropped"
    assert followup.non_blocking_items(line) == [
        "`scripts/agents/postman.ps1:51`: the result is dropped"
    ]


def test_bare_label_line_stays_a_header():
    assert followup.non_blocking_items("**NON-BLOCKING:**\n1. a\n2. b") == ["a", "b"]


def test_indented_continuation_does_not_close_section():
    body = "NON-BLOCKING\n1. first\n\n   more text\n   - sub\n2. second\n"
    assert followup.non_blocking_items(body) == ["first", "second"]


def _run(monkeypatch, labels):
    calls = []
    review = f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->\nNON-BLOCKING: a.py:3 fix"

    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return json.dumps([comment(review)])
        return json.dumps(labels) if kind(argv) == "labels" else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    return labels_of(created(calls)[0])


def test_unlabelled_pr_gets_only_agent_ready(monkeypatch):
    assert _run(monkeypatch, []) == ["agent-ready"]


def test_source_pr_label_adds_safety_critical(monkeypatch):
    labels = _run(monkeypatch, [{"name": "safety-critical"}])
    assert labels == ["agent-ready", "safety-critical"]


def carried(old, new, login="github-actions[bot]"):
    why = "the head only adds the tester's own tests"
    return comment(
        f"REVIEW: APPROVE (carried over from {old}: {why})\n<!-- reviewed-sha: {new} -->", login
    )


def test_carried_over_review_keeps_the_original_findings():
    middle, last = "b" * 40, "c" * 40
    rows = [comment(REVIEW), carried(HEAD, middle), carried(middle, last)]
    assert followup.original_review(rows, last) == REVIEW


def test_carried_over_review_never_reads_an_untrusted_original():
    new = "b" * 40
    rows = [comment(REVIEW, login="someone"), carried(HEAD, new)]
    assert followup.original_review(rows, new) is None


def test_reviews_carried_from_each_other_end_the_search():
    new = "b" * 40
    rows = [carried(new, HEAD), carried(HEAD, new)]
    assert followup.non_blocking_items(followup.original_review(rows, new)) == []


def test_issue_lists_findings_of_a_carried_over_review(monkeypatch):
    calls = []
    new = "b" * 40

    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return json.dumps([comment(REVIEW), carried(HEAD, new)])
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", new)
    body = body_of(created(calls)[0])
    assert "scripts/x.py:3" in body
    assert f"head {new}" in body


def test_gh_error_text_is_not_swallowed(monkeypatch):
    seen = {}

    def fake_run(argv, **options):
        seen.update(options)
        return subprocess.CompletedProcess(argv, 0, stdout="[]")

    monkeypatch.setattr(followup.subprocess, "run", fake_run)
    assert followup.gh("api", "x") == "[]"
    assert seen["check"] is True
    assert not seen.get("capture_output")
    assert seen.get("stderr") is None


def filed(monkeypatch, review_items, existing=(), head=HEAD):
    calls = []
    review = f"REVIEW: APPROVE\n<!-- reviewed-sha: {head} -->\nNON-BLOCKING\n"
    review += "".join(f"{n}. {item}\n" for n, item in enumerate(review_items, 1))

    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return json.dumps([comment(review)])
        if kind(argv) == "list":
            rows = [*existing, *({"body": body_of(c)} for c in created(calls))]
            return "".join(json.dumps(rows[i : i + 100]) for i in range(0, len(rows), 100))
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", head)
    return created(calls)


def earlier(body, **extra):
    return {"body": body, **extra}


def test_marker_past_the_first_page_stops_a_duplicate(monkeypatch):
    others = [earlier(f"issue {n}") for n in range(150)]
    marker = earlier(f"<!-- followup-of: PR #7 head {HEAD} -->")
    assert filed(monkeypatch, ["a.py:1 rename"], [*others, marker]) == []


def test_pull_request_rows_of_the_listing_are_skipped(monkeypatch):
    row = earlier(f"<!-- followup-of: PR #7 head {HEAD} -->", pull_request={})
    assert len(filed(monkeypatch, ["a.py:1 rename"], [row])) == 1


def test_malformed_listing_rows_do_not_hide_the_marker(monkeypatch):
    marker = earlier(f"<!-- followup-of: PR #7 head {HEAD} -->")
    assert filed(monkeypatch, ["a.py:1 rename"], [None, "x", 5, {}, marker]) == []


def test_same_findings_on_a_newer_head_are_not_filed_again(monkeypatch):
    old = f"- a.py:1 rename\r\n- b\r\n\r\n<!-- followup-of: PR #7 head {HEAD} -->"
    new = "b" * 40
    assert filed(monkeypatch, ["a.py:1 rename", "b"], [earlier(old)], new) == []
    assert filed(monkeypatch, ["b"], [earlier(old)], new) == []


def test_only_the_new_findings_of_a_newer_head_are_filed(monkeypatch):
    old = f"- a.py:1 rename\n\n<!-- followup-of: PR #7 head {HEAD} -->"
    [issue] = filed(monkeypatch, ["a.py:1 rename", "c.py:2 new"], [earlier(old)], "b" * 40)
    assert "c.py:2 new" in body_of(issue)
    assert "a.py:1" not in body_of(issue)


def test_findings_of_another_pr_do_not_hide_these(monkeypatch):
    other = f"- a.py:1 rename\n\n<!-- followup-of: PR #70 head {HEAD} -->"
    assert len(filed(monkeypatch, ["a.py:1 rename"], [earlier(other)], "b" * 40)) == 1


def test_files_lists_named_paths_and_their_tests(monkeypatch):
    [issue] = filed(
        monkeypatch,
        [
            "`scripts/agents/wait-inbox.ps1:36`: see https://example.test/a/b.py",
            "CLAUDE.md and estop.js, tests/test_x.py, verify\\features\\hub.md.",
        ],
    )
    files = body_of(issue).split("## Files\n")[1].split("\n\n")[0].splitlines()
    assert files == [
        "- scripts/agents/wait-inbox.ps1",
        "- CLAUDE.md",
        "- tests/test_x.py",
        "- verify/features/hub.md",
        "- tests/test_wait_inbox.py",
    ]


def test_each_finding_gets_a_box_plus_a_regression_test(monkeypatch):
    [issue] = filed(monkeypatch, ["one", "two"])
    criteria = body_of(issue).split("## Acceptance criteria\n")[1].split("\n\n")[0]
    assert criteria.splitlines() == [
        "- [ ] Fixed: one",
        "- [ ] Fixed: two",
        "- [ ] A regression test fails without the fix",
    ]


def test_findings_that_one_issue_may_not_hold_are_split(monkeypatch):
    items = ["scripts/a.py:1 x", "infra/ansible/roles/base/tasks/main.yml:2 y"]
    first, last = filed(monkeypatch, items)
    assert f"followup-part-of: PR #7 head {HEAD}" in body_of(first)
    assert f"followup-of: PR #7 head {HEAD}" in body_of(last)
    assert "- tests/test_base.py" in body_of(last)
    [rest] = filed(monkeypatch, items, [earlier(body_of(first))])
    assert f"- {items[1]}" in body_of(rest)
    assert "scripts/a.py" not in body_of(rest)
    assert filed(monkeypatch, items, [earlier(body_of(first)), earlier(body_of(last))]) == []


CODE = "`scripts/a.py:3`: rename the helper"
OTHER = "`scripts/b.py:9`: the log is never rotated"
SAFETY = "`src/mlc/agent/estop.py:4`: the timeout is untested"
CLAUDE = "`.claude/agents/lead.md:5`: the step is stale"
OLD = "`scripts/old.py:1`: an earlier finding"


def waiting(items=(OLD,), pr=5):
    head = "d" * 40
    return followup.issue_body(
        followup.intro_for(pr, head), list(items), f"followup-of: PR #{pr} head {head}"
    )


def run(monkeypatch, github, head=HEAD):
    monkeypatch.setattr(followup, "gh", github)
    followup.main("7", head)
    return github.rows


def names(row):
    return {label["name"] for label in row["labels"]}


def section(row, heading):
    return row["body"].split(f"## {heading}\n")[1].split("\n\n")[0].splitlines()


def test_a_finding_goes_into_the_waiting_issue(monkeypatch):
    github = FakeGitHub([CODE])
    github.add(waiting(), "agent-ready")
    [row] = run(monkeypatch, github)
    assert f"- {OLD}" in row["body"]
    assert f"findings from PR #7 at {HEAD[:7]}" in row["body"]
    assert f"- [ ] Fixed: {CODE}" in section(row, "Acceptance criteria")
    assert f"- [ ] Fixed: {OLD}" in section(row, "Acceptance criteria")
    assert set(section(row, "Files")) == {
        "- scripts/old.py",
        "- tests/test_old.py",
        "- scripts/a.py",
        "- tests/test_a.py",
    }
    assert row["body"].endswith(f"<!-- followup-of: PR #7 head {HEAD} -->")


def test_running_twice_after_extending_adds_nothing(monkeypatch):
    github = FakeGitHub([CODE])
    github.add(waiting(), "agent-ready")
    [row] = run(monkeypatch, github)
    once = row["body"]
    [row] = run(monkeypatch, github)
    assert row["body"] == once


@pytest.mark.parametrize("state", ["open", "closed"])
def test_a_finding_added_to_an_issue_is_not_filed_again_on_a_newer_head(monkeypatch, state):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    run(monkeypatch, github)
    row["state"] = state
    row["body"] = row["body"].replace("\n", "\r\n")
    once = row["body"]
    github.review([CODE], "b" * 40)
    assert run(monkeypatch, github, "b" * 40) == [row]
    assert row["body"] == once


def test_the_same_text_from_another_pr_in_a_closed_shared_issue_does_not_hide_it(monkeypatch):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    run(monkeypatch, github)
    row["state"] = "closed"
    github.review([OLD], "b" * 40)
    assert len(run(monkeypatch, github, "b" * 40)) == 2


@pytest.mark.parametrize(
    ("labels", "extra"),
    [
        (("agent-ready", "in-progress"), {}),
        (("agent-ready", "safety-critical"), {}),
        (("agent-ready", "needs-human"), {}),
        (("agent-ready", "blocked"), {}),
        ((), {}),
        (("agent-ready",), {"state": "closed"}),
        (("agent-ready",), {"body": "- an ordinary issue\n\n## Acceptance criteria\n\n## Files\n"}),
        (("agent-ready",), {"body": waiting().replace("## Files", "## Paths")}),
        (("agent-ready",), {"body": waiting([f"scripts/f{n}.ps1:1 x" for n in range(4)])}),
        (("agent-ready",), {"body": waiting(["infra/ansible/roles/base/tasks/main.yml:2 y"])}),
        (("agent-ready",), {"body": waiting([CLAUDE])}),
        (("agent-ready",), {"body": waiting(["x" * 11000])}),
        (("agent-ready",), {"body": None}),
        (("agent-ready",), {"labels": "agent-ready"}),
        (("agent-ready",), {"number": None}),
    ],
)
def test_an_issue_that_may_not_take_the_finding_is_left_alone(monkeypatch, labels, extra):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), *labels)
    row.update(extra)
    before = dict(row)
    old, new = run(monkeypatch, github)
    assert old == before
    assert f"- {CODE}" in new["body"]


def test_an_issue_an_open_pr_already_closes_is_started(monkeypatch):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    github.add(f"Closes #{row['number']}", pull_request={})
    run(monkeypatch, github)
    assert CODE not in row["body"]
    assert f"- {CODE}" in github.rows[-1]["body"]


def test_an_issue_started_since_the_listing_is_not_extended(monkeypatch):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    github.before_read = lambda r: r["labels"].append({"name": "in-progress"})
    run(monkeypatch, github)
    assert CODE not in row["body"]
    assert f"- {CODE}" in github.rows[1]["body"]


def test_an_edit_made_since_the_listing_is_kept(monkeypatch):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    github.before_read = lambda r: r.update(body="Edited by hand.\n\n" + r["body"])
    run(monkeypatch, github)
    assert row["body"].startswith("Edited by hand.")
    assert f"- {CODE}" in row["body"]


def test_safety_findings_never_enter_an_issue_without_the_label(monkeypatch):
    github = FakeGitHub([CODE, SAFETY])
    plain = github.add(waiting(), "agent-ready")
    safe = github.add(waiting(pr=6), "agent-ready", "safety-critical")
    assert len(run(monkeypatch, github)) == 2
    assert CODE in plain["body"] and SAFETY not in plain["body"]
    assert SAFETY in safe["body"] and CODE not in safe["body"]


def test_a_new_issue_that_holds_a_safety_finding_has_the_label(monkeypatch):
    [row] = run(monkeypatch, FakeGitHub([CODE, SAFETY]))
    assert CODE in row["body"] and SAFETY in row["body"]
    assert names(row) == {"agent-ready", "safety-critical"}


@pytest.mark.parametrize("link", ["branch", "body"])
def test_a_pr_that_fixes_a_followup_issue_files_only_safety_findings(monkeypatch, link):
    github = FakeGitHub([CODE, SAFETY])
    fixed = github.add(waiting(), "agent-ready", "in-progress")
    other = github.add(waiting(pr=6), "agent-ready")
    if link == "branch":
        github.pull["head"]["ref"] = f"claude/issue-{fixed['number']}-x"
    else:
        github.pull = {"body": f"Closes #{fixed['number']}", "head": {"ref": "fix"}}
    before = other["body"]
    rows = run(monkeypatch, github)
    assert other["body"] == before
    assert len(rows) == 3
    assert SAFETY in rows[2]["body"] and CODE not in rows[2]["body"]
    assert "safety-critical" in names(rows[2])


def test_a_finding_on_a_safety_labelled_followup_fix_is_still_filed(monkeypatch):
    github = FakeGitHub([CODE], branch="claude/issue-100", pr_labels=["safety-critical"])
    fixed = github.add(waiting(), "agent-ready", "safety-critical")
    before = fixed["body"]
    rows = run(monkeypatch, github)
    assert fixed["body"] == before
    assert CODE in rows[1]["body"]


@pytest.mark.parametrize("pull", [None, [], {}, {"head": None, "body": 5}, {"head": {"ref": 1}}])
def test_an_unreadable_pull_still_files_the_finding(monkeypatch, pull):
    github = FakeGitHub([CODE])
    github.add(waiting(), "agent-ready", "in-progress")
    github.pull = pull
    assert CODE in run(monkeypatch, github)[1]["body"]


def test_claude_findings_are_never_grouped_with_others(monkeypatch):
    first, second = run(monkeypatch, FakeGitHub([CODE, CLAUDE, OTHER]))
    assert CODE in first["body"] and OTHER in first["body"]
    assert ".claude/" not in first["body"]
    assert CLAUDE in second["body"]


@pytest.mark.parametrize("call", ["read", "patch"])
def test_a_failed_extension_is_reported_and_filed_by_the_next_run(monkeypatch, capsys, call):
    github = FakeGitHub([CODE, SAFETY])
    row = github.add(waiting(), "agent-ready")
    before = row["body"]
    github.refuse = {call}
    with pytest.raises(subprocess.CalledProcessError):
        run(monkeypatch, github)
    assert "1 finding(s) not filed" in capsys.readouterr().err
    assert row["body"] == before
    assert SAFETY in github.rows[1]["body"]
    github.refuse = set()
    assert len(run(monkeypatch, github)) == 2
    assert CODE in row["body"]
    done = [r["body"] for r in github.rows]
    assert [r["body"] for r in run(monkeypatch, github)] == done


def test_an_issue_that_reads_as_no_object_is_a_failed_extension(monkeypatch):
    github = FakeGitHub([CODE])
    row = github.add(waiting(), "agent-ready")
    path = f"repos/{{owner}}/{{repo}}/issues/{row['number']}"
    monkeypatch.setattr(followup, "gh", lambda *a: "[]" if a[1:] == (path,) else github(*a))
    with pytest.raises(ValueError, match="cannot be read"):
        followup.main("7", HEAD)
    assert CODE not in row["body"]


def test_a_hung_gh_call_fails_and_does_not_block(monkeypatch):
    def hang(argv, **options):
        assert options["timeout"] <= 300
        raise subprocess.TimeoutExpired(argv, options["timeout"])

    monkeypatch.setattr(followup.subprocess, "run", hang)
    with pytest.raises(subprocess.TimeoutExpired):
        followup.main("7", HEAD)


@pytest.mark.parametrize(
    "item",
    [
        "pause leaves keys held",
        "the exit path does not release the keys",
        "a second stop is ignored",
        "`live_mode` is read once",
        "the server may bind to every address",
        "the token is logged",
        "a secret is printed",
    ],
)
def test_a_safety_term_without_a_path_is_filed_from_a_followup_fix(monkeypatch, item):
    github = FakeGitHub([CODE, item], branch="claude/issue-100")
    github.add(waiting(), "agent-ready", "in-progress")
    _, row = run(monkeypatch, github)
    assert f"- {item}" in row["body"] and CODE not in row["body"]
    assert "safety-critical" in names(row)


def test_an_issue_holds_at_most_eight_findings(monkeypatch):
    items = [f"remark {n} names no path" for n in range(10)]
    github = FakeGitHub(items)
    row = github.add(waiting(), "agent-ready")
    rows = run(monkeypatch, github)
    assert [r["body"].count("] Fixed: ") for r in rows] == [8, 3]
    row["body"] = row["body"].replace("[ ] Fixed", "[x] Fixed")
    github.review(["one more"], "b" * 40)
    run(monkeypatch, github, "b" * 40)
    assert "one more" not in row["body"] and "one more" in rows[1]["body"]


def test_a_new_batch_over_eight_findings_is_split(monkeypatch):
    rows = run(monkeypatch, FakeGitHub([f"remark {n} names no path" for n in range(10)]))
    assert [r["body"].count("] Fixed: ") for r in rows] == [8, 2]


@pytest.mark.parametrize("path", [".claude/skills/retro", ".claude/skills/retro/"])
def test_a_claude_folder_is_never_grouped_with_others(monkeypatch, path):
    item = f"`{path}`: the step is stale"
    github = FakeGitHub([CODE, item])
    first, second = run(monkeypatch, github)
    assert CODE in first["body"] and path not in first["body"]
    assert section(second, "Files")[0] == f"- {path}"
    github.review([OTHER], "b" * 40)
    run(monkeypatch, github, "b" * 40)
    assert OTHER in first["body"] and OTHER not in second["body"]
