import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_pr_gate_functional import OWN, run_gate
from workflow_steps import fires, steps

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "require-test-verdict.sh"
HEAD = "a" * 40
OLD = "1" * 40
PARENT = "p" * 40

GH_STUB = """#!/usr/bin/env bash
filter=""
prev=""
for a in "$@"; do
  [ "$prev" = "--jq" ] && filter="$a"
  prev="$a"
done
case "$1 $2" in
  "api -X") { printf '%s\\t' "$@"; echo; } >> "${STUB_STATUSES:-/dev/null}" ;;
  "api "*) jq -r "$filter" "$STUB_COMMENTS" ;;
  "pr view") echo "${STUB_STATE:-OPEN}" ;;
  "pr comment") shift 2; printf '%s\\0' "$@" >> "$STUB_POSTED" ;;
esac
"""


def _comment(c):
    login, body = c if isinstance(c, tuple) else ("claude[bot]", c)
    return {"user": {"login": login}, "body": body}


def run(tmp_path, comments, outcome="success", parent=None, state="OPEN"):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    stub = tmp_path / "comments.json"
    stub.write_text(json.dumps([_comment(c) for c in comments]))
    posted = tmp_path / "posted"
    posted.touch()
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "STUB_COMMENTS": str(stub),
        "STUB_POSTED": str(posted),
        "STUB_STATE": state,
    }
    argv = ["bash", str(SCRIPT), "7", HEAD, outcome] + ([parent] if parent else [])
    subprocess.run(argv, env=env, check=True)  # noqa: S603 - fixed script path, stubbed gh
    args = [a for a in posted.read_text().split("\0") if a]
    return args[args.index("--body") + 1] if args else None


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "SKIPPED"])
@pytest.mark.parametrize("login", ["claude[bot]", "github-actions[bot]"])
def test_existing_verdict_for_head_posts_nothing(tmp_path, verdict, login):
    body = f"| c | ok |\nFUNCTIONAL-TEST: {verdict}\n<!-- tested-sha: {HEAD} -->"
    assert run(tmp_path, [(login, body)]) is None


@pytest.mark.parametrize("outcome", ["failure", "success", "skipped"])
def test_missing_verdict_posts_infra(tmp_path, outcome):
    body = run(tmp_path, [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"], outcome)
    assert body.startswith("FUNCTIONAL-TEST: INFRA")
    assert outcome in body
    assert f"tester-fallback-sha: {HEAD}" in body
    assert f"tested-sha: {HEAD}" not in body
    assert ("the second attempt was not started" in body) is (outcome == "skipped")
    assert ("the tester finished without a verdict" in body) is (outcome != "skipped")


def test_verdict_and_marker_must_be_in_the_same_comment(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->", f"note tested-sha: {HEAD}"]
    assert run(tmp_path, bodies).startswith("FUNCTIONAL-TEST: INFRA")


@pytest.mark.parametrize(
    "comment",
    [
        ("Mascotte33", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"),
        f"> quoted FUNCTIONAL-TEST: PASS <!-- tested-sha: {HEAD} -->",
    ],
    ids=["untrusted-author", "quoted-verdict"],
)
def test_untrusted_or_quoted_verdict_does_not_count(tmp_path, comment):
    assert run(tmp_path, [comment]).startswith("FUNCTIONAL-TEST: INFRA")


def test_no_comments_at_all_posts_infra(tmp_path):
    assert run(tmp_path, []).startswith("FUNCTIONAL-TEST: INFRA")


@pytest.mark.parametrize("outcome", ["own-head", "success", "failure"])
def test_fallback_never_carries_a_parent_verdict_itself(tmp_path, outcome):
    comments = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->"]
    body = run(tmp_path, comments, outcome, PARENT)
    assert body.startswith("FUNCTIONAL-TEST: INFRA")
    assert "carried" not in body


@pytest.mark.parametrize(
    "comments,missing",
    [([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"], "false"), ([], "true")],
)
def test_check_mode_reports_and_posts_nothing(tmp_path, monkeypatch, comments, missing):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert run(tmp_path, comments, "check") is None
    assert out.read_text() == f"missing={missing}\n"


@pytest.mark.parametrize("outcome", ["check", "success"])
def test_tester_posted_timeout_infra_is_not_a_final_verdict(tmp_path, monkeypatch, outcome):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    infra = "FUNCTIONAL-TEST: INFRA (uv run pytest -q tests/test_x.py timed out)"
    body = run(tmp_path, [f"{infra}\n<!-- tested-sha: {HEAD} -->"], outcome)
    if outcome == "check":
        assert body is None
        assert out.read_text() == "missing=true\n"
    else:
        assert f"tester-fallback-sha: {HEAD}" in body


def test_bot_head_posts_a_clear_fail_that_does_not_block_a_rerun(tmp_path):
    body = run(tmp_path, [], outcome="bot-head")
    assert body.startswith("FUNCTIONAL-TEST: FAIL (head ")
    assert "pushed by a bot" in body
    assert "builder or owner account" in body
    assert f"<!-- tester-fallback-sha: {HEAD} -->" in body
    assert "tested-sha" not in body


def test_bot_head_with_a_verdict_already_posts_nothing(tmp_path):
    body = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"
    assert run(tmp_path, [body], outcome="bot-head") is None


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
@pytest.mark.parametrize("outcome", ["failure", "bot-head", "own-head"])
def test_pr_merged_before_the_fallback_gets_no_verdict(tmp_path, state, outcome):
    assert run(tmp_path, [], outcome=outcome, parent=PARENT, state=state) is None


def _gate_then_fallback(tmp_path, monkeypatch, comments, **commit):
    gate_dir, verdict_dir = tmp_path / "gate", tmp_path / "verdict"
    gate_dir.mkdir()
    verdict_dir.mkdir()
    got = run_gate(gate_dir, ["src/a.py"], comments, actor="claude[bot]", **commit)
    verdict_step = next(s for s in steps("functional-test") if "OUTCOME" in s.get("env", {}))
    assert got["test_action"] == "fallback"
    assert fires(verdict_step, "test_action", got["test_action"])
    assert verdict_step["env"]["OWN_COMMIT"] == "${{ steps.gate.outputs.own_commit }}"
    monkeypatch.setenv("OWN_COMMIT", got["own_commit"])
    return run(verdict_dir, [], outcome="bot-head")


@pytest.mark.parametrize(
    "comments",
    [[], [f"FUNCTIONAL-TEST: INFRA (timed out)\n<!-- tested-sha: {PARENT} -->"]],
    ids=["verdict-not-posted-yet", "parent-infra"],
)
def test_testers_tests_commit_ahead_of_its_verdict_gets_no_bot_head_fail(
    tmp_path, monkeypatch, comments
):
    body = _gate_then_fallback(tmp_path, monkeypatch, comments, message=OWN)
    assert body.startswith("FUNCTIONAL-TEST: INFRA")
    assert "pushed by a bot" not in body
    assert f"<!-- tester-fallback-sha: {HEAD} -->" in body
    assert "tested-sha" not in body


@pytest.mark.parametrize(
    "commit",
    [
        {"message": "feat: x\n"},
        {"message": OWN, "write": ("src/a.py",)},
        {"message": OWN, "author": "someone"},
    ],
    ids=["other-subject", "touches-src", "untrusted-author"],
)
def test_any_other_bot_head_still_gets_the_bot_head_fail(tmp_path, monkeypatch, commit):
    body = _gate_then_fallback(tmp_path, monkeypatch, [], **commit)
    assert body.startswith("FUNCTIONAL-TEST: FAIL")
    assert "pushed by a bot" in body


@pytest.mark.parametrize("key", ["agent", "retry"])
def test_tester_is_told_to_post_the_verdict_before_it_pushes(key):
    prompt = " ".join(
        next(s for s in steps("functional-test") if s.get("id") == key)["with"]["prompt"].split()
    )
    assert "Post the verdict comment before you push." in prompt
    assert "only after `gh pr comment` posted a PASS or FAIL" in prompt
    assert "single commit on top of ${{ steps.gate.outputs.head }}" in prompt
    assert "after INFRA push nothing" in prompt
