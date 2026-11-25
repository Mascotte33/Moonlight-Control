import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "require-test-verdict.sh"
HEAD = "a" * 40
OLD = "1" * 40

GH_STUB = """#!/usr/bin/env bash
case "$1 $2" in
  "api "*) jq -r '.[].body | @json' "$STUB_COMMENTS" ;;
  "pr comment") shift 2; printf '%s\\0' "$@" >> "$STUB_POSTED" ;;
esac
"""


def run(tmp_path, bodies, outcome="success"):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    comments = tmp_path / "comments.json"
    comments.write_text(json.dumps([{"body": b} for b in bodies]))
    posted = tmp_path / "posted"
    posted.touch()
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "STUB_COMMENTS": str(comments),
        "STUB_POSTED": str(posted),
    }
    subprocess.run(["bash", str(SCRIPT), "7", HEAD, outcome], env=env, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    args = [a for a in posted.read_text().split("\0") if a]
    return args[args.index("--body") + 1] if args else None


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "SKIPPED"])
def test_existing_verdict_for_head_posts_nothing(tmp_path, verdict):
    body = f"| c | ok |\nFUNCTIONAL-TEST: {verdict}\n<!-- tested-sha: {HEAD} -->"
    assert run(tmp_path, [body]) is None


@pytest.mark.parametrize("outcome", ["failure", "success", "skipped"])
def test_missing_verdict_posts_fail(tmp_path, outcome):
    body = run(tmp_path, [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"], outcome)
    assert body.startswith("FUNCTIONAL-TEST: FAIL")
    assert outcome in body
    assert f"tester-fallback-sha: {HEAD}" in body
    assert f"tested-sha: {HEAD}" not in body


def test_verdict_and_marker_must_be_in_the_same_comment(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->", f"note tested-sha: {HEAD}"]
    assert run(tmp_path, bodies).startswith("FUNCTIONAL-TEST: FAIL")


def test_no_comments_at_all_posts_fail(tmp_path):
    assert run(tmp_path, []).startswith("FUNCTIONAL-TEST: FAIL")


@pytest.mark.parametrize("last", ["PASS", "FAIL"])
def test_own_head_carries_the_last_verdict_forward(tmp_path, last):
    bodies = [
        f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {'0' * 40} -->",
        f"FUNCTIONAL-TEST: {last}\n<!-- tested-sha: {OLD} -->",
    ]
    body = run(tmp_path, bodies, "own-head")
    assert body.startswith(f"FUNCTIONAL-TEST: {last} (carried over")
    assert f"tested-sha: {HEAD}" in body


def test_own_head_without_any_earlier_verdict_fails_safe(tmp_path):
    body = run(tmp_path, ["REVIEW: APPROVE"], "own-head")
    assert body.startswith("FUNCTIONAL-TEST: FAIL (carried over")
