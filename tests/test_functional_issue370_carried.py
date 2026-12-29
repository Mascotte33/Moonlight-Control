import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
from followup_rest import body_of, created, kind

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "followup_issue_370", ROOT / "scripts" / "agents" / "followup-issue.py"
)
followup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(followup)

A, B, C = "a" * 40, "b" * 40, "c" * 40


def review(sha, finding="x.py:3 rename"):
    return (
        "## Review\n\n**NON-BLOCKING**\n\n"
        f"1. {finding}\n\nREVIEW: APPROVE\n<!-- reviewed-sha: {sha} -->"
    )


def written_by_workflow(old, new, why):
    text = (ROOT / ".github/workflows/review.yml").read_text(encoding="utf-8")
    body = re.search(r'gh pr comment "\$PR" --body "(REVIEW: .*?-->)"', text, re.S).group(1)
    values = {"carry_review": "APPROVE", "carry_from": old, "carry_why": why, "head": new}
    body = re.sub(r"\$\{\{ steps\.gate\.outputs\.(\w+) \}\}", lambda m: values[m[1]], body)
    return "\n".join(line.strip() for line in body.splitlines())


def gate_reasons():
    gate = (ROOT / "scripts/ci/pr-gate.sh").read_text(encoding="utf-8")
    return re.findall(r'carry_why="([^"]+)"', gate)


def row(body, minute, login="github-actions[bot]"):
    return {
        "body": body,
        "user": {"login": login},
        "created_at": f"2026-12-28T10:{minute:02d}:00Z",
    }


def run(monkeypatch, rows, head, fail=None):
    calls = []

    def fake_gh(*argv):
        calls.append(argv)
        if fail == kind(argv):
            raise subprocess.CalledProcessError(1, argv)
        if kind(argv) == "comments":
            return json.dumps(rows)
        return "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", head)
    return [body_of(c) for c in created(calls)]


@pytest.mark.parametrize("why", gate_reasons())
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_the_workflow_carry_comment_is_followed(monkeypatch, why, newline):
    carried = written_by_workflow(A, B, why).replace("\n", newline)
    [body] = run(monkeypatch, [row(review(A), 1), row(carried, 2)], B)
    assert "x.py:3 rename" in body
    assert f"followup-of: PR #7 head {B}" in body


def test_every_gate_carry_reason_was_read():
    assert len(gate_reasons()) == 3


def test_mixed_batch_picks_the_origin_of_the_chain(monkeypatch):
    rows = [
        row(written_by_workflow(B, C, "rebase"), 3),
        "not a comment",
        {},
        {"body": None, "user": None},
        row(review("d" * 40, "other.py:1 unrelated"), 4),
        row(written_by_workflow(A, B, "merge"), 2),
        row(review(A), 1),
    ]
    [body] = run(monkeypatch, rows, C)
    assert "x.py:3 rename" in body
    assert "other.py" not in body


@pytest.mark.parametrize("login", ["mallory", "claude", "github-actions"])
def test_an_untrusted_carry_comment_cannot_redirect(monkeypatch, login):
    rows = [
        row(review(A, "old.py:1 stale"), 1),
        row(review(B, "new.py:2 current"), 2),
        row(written_by_workflow(A, B, "rebase"), 3, login),
    ]
    [body] = run(monkeypatch, rows, B)
    assert "new.py:2" in body
    assert "old.py" not in body


def test_untrusted_original_at_the_end_of_a_chain_opens_nothing(monkeypatch):
    rows = [
        row(review(A), 1, "mallory"),
        row(written_by_workflow(A, B, "rebase"), 2),
        row(written_by_workflow(B, C, "rebase"), 3),
    ]
    assert run(monkeypatch, rows, C) == []


def test_missing_original_opens_nothing(monkeypatch):
    assert run(monkeypatch, [row(written_by_workflow(A, B, "rebase"), 1)], B) == []


def test_a_comment_carried_from_itself_terminates(monkeypatch):
    assert run(monkeypatch, [row(written_by_workflow(A, A, "rebase"), 1)], A) == []


@pytest.mark.parametrize("call", ["comments", "list", "labels", "create"])
def test_a_failing_gh_call_is_not_swallowed(monkeypatch, call):
    rows = [row(review(A), 1), row(written_by_workflow(A, B, "rebase"), 2)]
    with pytest.raises(subprocess.CalledProcessError):
        run(monkeypatch, rows, B, fail=call)
