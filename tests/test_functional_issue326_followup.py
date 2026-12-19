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
    clean = [r for r in rows if isinstance(r, dict)]
    assert followup.review_body(clean, HEAD) == REVIEW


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
    search = next(c for c in calls if c[:2] == ("issue", "list"))[5]
    created = next(c for c in calls if c[:2] == ("issue", "create"))
    assert search.split('"')[1] in created[-1]


def test_followup_precedes_merge_in_postman_actions():
    text = (Path(__file__).parents[1] / "scripts/agents/escalation.ps1").read_text()
    assert text.index('Add-Action "followup"') < text.index('Add-Action "merge"')
