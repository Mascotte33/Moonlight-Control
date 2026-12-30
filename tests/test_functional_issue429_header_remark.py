import json
import time

import pytest
from followup_rest import body_of, created, kind
from test_followup_issue import HEAD, comment, followup

OLDER = "c" * 40
LIST = "\n\n1. `src/mlc/hub/app.py:3`: first.\n   Fix: one.\n2. `src/mlc/hub/app.py:9`: last.\n"
FOUND = ["`src/mlc/hub/app.py:3`: first.", "`src/mlc/hub/app.py:9`: last."]


def run(monkeypatch, reviews, issues=()):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        rows = {"comments": [comment(r) for r in reviews], "list": list(issues)}
        return json.dumps(rows.get(kind(argv), []))

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    return [body_of(issue) for issue in created(calls)]


def review(text, sha=HEAD, verdict="REVIEW: APPROVE"):
    return f"{text}\n\n{verdict}\n<!-- reviewed-sha: {sha} -->"


@pytest.mark.parametrize(
    "remark", ["(all still open)", "(2/3 still open).", "(e.g. from the last round)"]
)
def test_the_filed_issue_lists_the_findings_and_not_the_remark(monkeypatch, remark):
    [body] = run(monkeypatch, [review(f"**NON-BLOCKING** {remark}{LIST}")])
    assert all(f"- [ ] Fixed: {finding}" in body for finding in FOUND)
    assert remark.rstrip(".") not in body


def test_a_bracket_finding_with_no_list_is_filed(monkeypatch):
    [body] = run(monkeypatch, [review("**NON-BLOCKING** (estop test is missing)")])
    assert "- [ ] Fixed: (estop test is missing)" in body


@pytest.mark.parametrize(
    "text",
    [
        "**NON-BLOCKING** (none)\n\n1. Safety: pass\n2. Tests: pass",
        "**NON-BLOCKING** (this round)\n\nNone.",
        "**NON-BLOCKING** (this round)\n- **None**",
    ],
)
def test_none_opens_no_issue(monkeypatch, text):
    assert run(monkeypatch, [review(text)]) == []


def test_a_carried_over_review_keeps_the_findings_below_a_remark(monkeypatch):
    first = review(f"**NON-BLOCKING** (2/3 still open){LIST}", OLDER)
    carried = review("", verdict=f"REVIEW: APPROVE (carried over from {OLDER})")
    [body] = run(monkeypatch, [first, carried])
    assert all(f"- [ ] Fixed: {finding}" in body for finding in FOUND)


def test_a_blocking_list_after_a_remark_is_not_filed():
    text = "**NON-BLOCKING** (test is missing)\n\n**BLOCKING**\n\n1. broken stop\n"
    assert followup.non_blocking_items(text) == ["(test is missing)"]


def test_dropping_a_remark_never_drops_an_earlier_finding():
    text = f"NON-BLOCKING: earlier\n\n**NON-BLOCKING** (still open){LIST}\nNone\n"
    assert followup.non_blocking_items(text) == ["earlier", *FOUND]


def test_a_long_header_line_is_parsed_quickly():
    line = "**NON-BLOCKING** (" + "x" * 5000 + ")" + "*:. " * 5000 + "end"
    start = time.monotonic()
    assert len(followup.non_blocking_items(line)) == 1
    assert time.monotonic() - start < 5
