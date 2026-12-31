import importlib.util
import json
from pathlib import Path

import pytest
from followup_rest import body_of, created, kind, labels_of

SPEC = importlib.util.spec_from_file_location(
    "followup_issue_530", Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
)
followup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(followup)

HEAD = "d" * 40
FIRST = "`scripts/run.py:31`: the exit path waits."
LAYOUTS = {
    "header": "**NON-BLOCKING**\n1. ",
    "inline": "**NON-BLOCKING:** ",
    "numbered": "1. **NON-BLOCKING** ",
    "bullet": "- NON-BLOCKING: ",
}
LOWER = {
    "plain": "   Keys stay held after estop.",
    "sub-point": "   - Keys stay held after estop.",
    "after a blank line": "\n   Keys stay held after estop.",
    "starts with Blocking": "   Blocking here keeps the keys held after estop.",
    "code with a comment": "   ```\n   # keys stay held after estop\n   ```",
}


def run(monkeypatch, text, bodies=(), head=HEAD):
    calls = []
    review = f"REVIEW: APPROVE\n<!-- reviewed-sha: {head} -->\n\n{text}\n"
    row = {
        "body": review,
        "user": {"login": "github-actions[bot]"},
        "created_at": "2026-12-31T10:00:00Z",
    }

    def fake_gh(*argv):
        calls.append(argv)
        if kind(argv) == "comments":
            return json.dumps([row])
        if kind(argv) == "list":
            return json.dumps([{"body": b} for b in bodies])
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", head)
    return created(calls)


@pytest.mark.parametrize("lower", LOWER.values(), ids=LOWER)
@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
def test_indented_text_is_filed_and_checked_in_every_review_layout(monkeypatch, start, lower):
    [issue] = run(monkeypatch, f"{start}{FIRST}\n{lower}")
    findings = body_of(issue).split("## Acceptance criteria\n")[0]
    assert all(line.strip() in findings for line in lower.splitlines())
    assert labels_of(issue) == ["agent-ready", "safety-critical"]


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
def test_a_first_line_filed_by_the_old_script_is_not_filed_again(monkeypatch, start):
    old = f"- {FIRST}\n\n<!-- followup-of: PR #7 head {'e' * 40} -->"
    assert run(monkeypatch, f"{start}{FIRST}\n{LOWER['plain']}", [old]) == []


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
@pytest.mark.parametrize("head", [HEAD, "f" * 40])
def test_a_second_run_adds_nothing_in_every_review_layout(monkeypatch, start, head):
    text = f"{start}{FIRST}\n{LOWER['sub-point']}"
    [issue] = run(monkeypatch, text)
    assert run(monkeypatch, text, [body_of(issue)], head) == []
