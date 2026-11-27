import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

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
  "api "*) jq -r "$filter" "$STUB_COMMENTS" ;;
  "pr comment") shift 2; printf '%s\\0' "$@" >> "$STUB_POSTED" ;;
esac
"""


def _comment(c):
    login, body = c if isinstance(c, tuple) else ("claude[bot]", c)
    return {"user": {"login": login}, "body": body}


def run(tmp_path, comments, outcome="success", parent=None):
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
def test_missing_verdict_posts_fail(tmp_path, outcome):
    body = run(tmp_path, [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"], outcome)
    assert body.startswith("FUNCTIONAL-TEST: FAIL")
    assert outcome in body
    assert f"tester-fallback-sha: {HEAD}" in body
    assert f"tested-sha: {HEAD}" not in body


def test_verdict_and_marker_must_be_in_the_same_comment(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->", f"note tested-sha: {HEAD}"]
    assert run(tmp_path, bodies).startswith("FUNCTIONAL-TEST: FAIL")


@pytest.mark.parametrize(
    "comment",
    [
        ("Mascotte33", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"),
        f"> quoted FUNCTIONAL-TEST: PASS <!-- tested-sha: {HEAD} -->",
    ],
    ids=["untrusted-author", "quoted-verdict"],
)
def test_untrusted_or_quoted_verdict_does_not_count(tmp_path, comment):
    assert run(tmp_path, [comment]).startswith("FUNCTIONAL-TEST: FAIL")


def test_no_comments_at_all_posts_fail(tmp_path):
    assert run(tmp_path, []).startswith("FUNCTIONAL-TEST: FAIL")


@pytest.mark.parametrize("verdict", ["PASS", "FAIL"])
def test_own_head_carries_the_parents_verdict(tmp_path, verdict):
    other = "FAIL" if verdict == "PASS" else "PASS"
    comments = [
        f"FUNCTIONAL-TEST: {verdict}\n<!-- tested-sha: {PARENT} -->",
        f"FUNCTIONAL-TEST: {other}\n<!-- tested-sha: {OLD} -->",
    ]
    body = run(tmp_path, comments, "own-head", PARENT)
    assert body.startswith(f"FUNCTIONAL-TEST: {verdict} (carried over from {PARENT}")
    assert f"tested-sha: {HEAD}" in body


@pytest.mark.parametrize(
    "comments,parent",
    [
        ([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"], PARENT),
        ([("Mascotte33", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->")], PARENT),
        ([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->"], None),
        (["REVIEW: APPROVE"], PARENT),
    ],
    ids=["other-sha-pass", "untrusted-parent-pass", "no-parent", "no-verdict"],
)
def test_own_head_without_a_trusted_parent_verdict_fails_safe(tmp_path, comments, parent):
    body = run(tmp_path, comments, "own-head", parent)
    assert body.startswith("FUNCTIONAL-TEST: FAIL (carried over")


@pytest.mark.parametrize(
    "comments,missing",
    [([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"], "false"), ([], "true")],
)
def test_check_mode_reports_and_posts_nothing(tmp_path, monkeypatch, comments, missing):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert run(tmp_path, comments, "check") is None
    assert out.read_text() == f"missing={missing}\n"
