import importlib.util
import json
import subprocess
from pathlib import Path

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
        if argv[0] == "api":
            return "[" + json.dumps(comment(REVIEW)) + "]"
        if argv[:2] == ("issue", "list"):
            assert "--search" not in argv
            assert argv[argv.index("--state") + 1] == "all"
            return json.dumps(
                [{"body": None}] + [{"body": c[-1]} for c in calls if c[:2] == ("issue", "create")]
            )
        return ""

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    followup.main("7", HEAD)
    created = [c for c in calls if c[:2] == ("issue", "create")]
    assert len(created) == 1
    assert "agent-ready" in created[0]
    assert "scripts/x.py:3" in created[0][-1]


def test_no_issue_without_non_blocking_items(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        return "[" + json.dumps(comment(f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->")) + "]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    assert not [c for c in calls if c[:2] == ("issue", "create")]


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
        return json.dumps([comment(review)]) if argv[0] == "api" else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    created = next(c for c in calls if c[:2] == ("issue", "create"))
    assert "agent-ready,safety-critical" in created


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
        if argv[0] == "api":
            return json.dumps([comment(review)])
        return json.dumps({"labels": labels}) if argv[:2] == ("pr", "view") else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    return next(c for c in calls if c[:2] == ("issue", "create"))


def test_unlabelled_pr_gets_only_agent_ready(monkeypatch):
    created = _run(monkeypatch, [])
    assert "agent-ready" in created
    assert "agent-ready,safety-critical" not in created


def test_source_pr_label_adds_safety_critical(monkeypatch):
    assert "agent-ready,safety-critical" in _run(monkeypatch, [{"name": "safety-critical"}])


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
        if argv[0] == "api":
            return json.dumps([comment(REVIEW), carried(HEAD, new)])
        return "{}" if argv[:2] == ("pr", "view") else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", new)
    created = next(c for c in calls if c[:2] == ("issue", "create"))
    assert "scripts/x.py:3" in created[-1]
    assert f"head {new}" in created[-1]


def test_gh_error_text_is_not_swallowed(monkeypatch):
    seen = {}

    def fake_run(argv, **options):
        seen.update(options)
        return subprocess.CompletedProcess(argv, 0, stdout="[]")

    monkeypatch.setattr(followup.subprocess, "run", fake_run)
    assert followup.gh("issue", "list") == "[]"
    assert seen["check"] is True
    assert not seen.get("capture_output")
    assert seen.get("stderr") is None
