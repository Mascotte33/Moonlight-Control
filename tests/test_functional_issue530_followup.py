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


FIXED = "2 (lock): fixed."
REMARK = "**Still open:** the worker ignores estop."


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
def test_a_tab_indented_line_after_a_blank_line_is_filed_and_checked(monkeypatch, start):
    [issue] = run(monkeypatch, f"{start}{FIRST}\n\n\tKeys stay held after estop.")
    assert "Keys stay held after estop." in body_of(issue)
    assert labels_of(issue) == ["agent-ready", "safety-critical"]


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
def test_an_open_remark_below_a_fix_report_is_filed_once(monkeypatch, start):
    text = f"{start}{FIXED}\n\n{REMARK}"
    [issue] = run(monkeypatch, text)
    assert REMARK in body_of(issue)
    assert labels_of(issue) == ["agent-ready", "safety-critical"]
    assert run(monkeypatch, text, [body_of(issue)], "f" * 40) == []


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
@pytest.mark.parametrize("below", ["", "\n\n**Checked**\n- estop still releases every key"])
def test_a_fix_report_with_nothing_open_files_nothing(monkeypatch, start, below):
    assert run(monkeypatch, f"{start}{FIXED}{below}") == []


@pytest.mark.parametrize("start", LAYOUTS.values(), ids=LAYOUTS)
@pytest.mark.parametrize(
    "header", ["**BLOCKING**", "BLOCKING:", "**Blocking**", "**Blocking:**", "### Blocking"]
)
def test_a_blocking_section_is_not_filed_with_the_finding_above(monkeypatch, start, header):
    [issue] = run(monkeypatch, f"{start}{FIRST}\n\n{header}\n1. Keys stay held after estop.")
    assert "Keys stay held" not in body_of(issue)
    assert labels_of(issue) == ["agent-ready"]
