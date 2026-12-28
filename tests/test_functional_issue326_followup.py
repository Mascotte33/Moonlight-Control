import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "followup_issue_fn", Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
)
followup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(followup)

HEAD = "c" * 40
REVIEW = (
    f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->\n\n**BLOCKING**\n- none\n\n"
    "**NON-BLOCKING**\n1. a.py:1 rename\n\n## Notes\n- not an item\n"
)


def comment(body, at="2026-12-19T10:00:00Z"):
    return {"body": body, "user": {"login": "github-actions[bot]"}, "created_at": at}


def test_section_ends_at_next_heading_with_bold_headers():
    assert followup.non_blocking_items(REVIEW) == ["a.py:1 rename"]


def test_non_dict_and_keyless_rows_do_not_hide_the_review():
    rows = [None, "x", 5, {}, {"body": None, "user": None}, comment(REVIEW)]
    assert followup.review_body(rows, HEAD) == REVIEW


def test_non_dict_row_in_stream_is_survivable(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        if argv[0] == "api":
            return json.dumps([None, 3, comment(REVIEW)])
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("9", HEAD)
    assert [c for c in calls if c[:2] == ("issue", "create")]


def test_paginated_concatenated_pages_are_read(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        if argv[0] == "api":
            return json.dumps([comment("hi")]) + json.dumps([comment(REVIEW)])
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("9", HEAD)
    assert [c for c in calls if c[:2] == ("issue", "create")]


def test_later_changes_requested_on_same_head_means_no_followup(monkeypatch):
    later = comment(
        f"REVIEW: CHANGES-REQUESTED\n<!-- reviewed-sha: {HEAD} -->\nNON-BLOCKING\n- none\n",
        at="2026-12-19T11:00:00Z",
    )
    assert followup.non_blocking_items(followup.review_body([comment(REVIEW), later], HEAD)) == []


def test_gh_failure_raises_without_creating(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        if argv[:2] == ("issue", "list"):
            raise subprocess.CalledProcessError(1, "gh")
        return json.dumps([comment(REVIEW)])

    monkeypatch.setattr(followup, "gh", fake_gh)
    with pytest.raises(subprocess.CalledProcessError):
        followup.main("9", HEAD)
    assert not [c for c in calls if c[:2] == ("issue", "create")]


def test_dedupe_marker_is_the_one_in_the_created_body(monkeypatch):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        return json.dumps([comment(REVIEW)]) if argv[0] == "api" else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("9", HEAD)
    created = next(c for c in calls if c[:2] == ("issue", "create"))
    assert f"followup-of: PR #9 head {HEAD}" in created[-1]

    def second_gh(*argv):
        assert argv[:2] != ("issue", "create")
        if argv[:2] == ("issue", "list"):
            return json.dumps([{"body": created[-1]}])
        return json.dumps([comment(REVIEW)]) if argv[0] == "api" else "[]"

    monkeypatch.setattr(followup, "gh", second_gh)
    followup.main("9", HEAD)


def test_followup_precedes_merge_in_postman_actions():
    text = (Path(__file__).parents[1] / "scripts/agents/escalation.ps1").read_text()
    assert text.index('Add-Action "followup"') < text.index('Add-Action "merge"')


@pytest.mark.parametrize(
    "body",
    ["NON-BLOCKING: none", "NON-BLOCKING none", "**NON-BLOCKING:** none", "NON-BLOCKINGS foo"],
)
def test_none_and_longer_words_are_not_items(body):
    assert followup.non_blocking_items(body) == []


def test_text_after_indented_continuation_and_blank_closes_section():
    assert followup.non_blocking_items("NON-BLOCKING\n1. a\n\n  cont\n\nplain\n2. b") == ["a"]
