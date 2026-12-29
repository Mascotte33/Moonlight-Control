import importlib.util
import json
from pathlib import Path

import pytest
from followup_rest import created, kind, labels_of

SPEC = importlib.util.spec_from_file_location(
    "followup_issue_labels", Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
)
followup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(followup)

OLD = "a" * 40
NEW = "b" * 40


def review(head):
    return {
        "body": f"REVIEW: APPROVE\n<!-- reviewed-sha: {head} -->\nNON-BLOCKING: docs/x.md:1 typo",
        "user": {"login": "github-actions[bot]"},
        "created_at": "2026-12-19T10:00:00Z",
    }


def make_gh(head, labels, existing, calls):
    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return json.dumps([review(head)])
        if kind(argv) == "labels":
            return json.dumps(labels)
        if kind(argv) == "list":
            body = f"items\n\nfollowup-of: PR #9 head {existing}"
            return json.dumps([{"body": body}] if existing else [])
        return ""

    return fake_gh


def test_labelled_source_pr_makes_issue_safety_critical(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(OLD, [{"name": "safety-critical"}], None, calls))
    followup.main("9", OLD)
    assert labels_of(created(calls)[0]) == ["agent-ready", "safety-critical"]


def test_unlabelled_source_pr_stays_agent_ready(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(OLD, [{"name": "other"}, None], None, calls))
    followup.main("9", OLD)
    assert labels_of(created(calls)[0]) == ["agent-ready"]


def test_new_head_is_filed_after_old_head_was(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(NEW, [], OLD, calls))
    followup.main("9", NEW)
    assert len(created(calls)) == 1


def test_same_head_is_deduplicated(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(OLD, [], OLD, calls))
    followup.main("9", OLD)
    assert created(calls) == []


def test_label_lookup_failure_creates_no_issue(monkeypatch):
    calls = []
    inner = make_gh(OLD, [], None, calls)

    def failing(*argv):
        if kind(argv) == "labels":
            raise RuntimeError("gh failed")
        return inner(*argv)

    monkeypatch.setattr(followup, "gh", failing)
    with pytest.raises(RuntimeError):
        followup.main("9", OLD)
    assert created(calls) == []
