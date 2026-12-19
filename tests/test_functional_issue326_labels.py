import importlib.util
import json
from pathlib import Path

import pytest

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
        if argv[0] == "api":
            return json.dumps([review(head)])
        if argv[:2] == ("pr", "view"):
            return json.dumps({"labels": labels})
        if argv[:2] == ("issue", "list"):
            marker = argv[argv.index("--search") + 1]
            return json.dumps([{"number": 1}] if existing and existing in marker else [])
        return ""

    return fake_gh


def created(calls):
    return [c for c in calls if c[:2] == ("issue", "create")]


def test_labelled_source_pr_makes_issue_safety_critical(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(OLD, [{"name": "safety-critical"}], None, calls))
    followup.main("9", OLD)
    assert "agent-ready,safety-critical" in created(calls)[0]


def test_unlabelled_source_pr_stays_agent_ready(monkeypatch):
    calls = []
    monkeypatch.setattr(followup, "gh", make_gh(OLD, [{"name": "other"}, None], None, calls))
    followup.main("9", OLD)
    assert created(calls)[0][created(calls)[0].index("--label") + 1] == "agent-ready"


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
        if argv[:2] == ("pr", "view"):
            raise RuntimeError("gh failed")
        return inner(*argv)

    monkeypatch.setattr(followup, "gh", failing)
    with pytest.raises(RuntimeError):
        followup.main("9", OLD)
    assert created(calls) == []
