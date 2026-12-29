import importlib.util
import json
import subprocess
from pathlib import Path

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
    assert filed(monkeypatch, items, [earlier(body_of(first))]) != []
    assert filed(monkeypatch, items, [earlier(body_of(first)), earlier(body_of(last))]) == []
