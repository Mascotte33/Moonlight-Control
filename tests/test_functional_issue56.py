import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from git_commit_repo import make_commit

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "scripts" / "ci" / "pr-gate.sh"
VERDICT = ROOT / "scripts" / "ci" / "require-test-verdict.sh"
HEAD = "a" * 40
OLD = "1" * 40
OWN_SUBJECT = "test: functional coverage for #56\n"

GH_STUB = """#!/usr/bin/env bash
set -euo pipefail
if [ "$1" = "pr" ] && [ "$2" = "comment" ]; then
  shift 2
  printf '%s\\0' "$@" >> "$STUB_POSTED"
  exit 0
fi
shift
path="" filter="."
while [ $# -gt 0 ]; do
  case "$1" in
    --jq) filter="$2"; shift 2 ;;
    -X|-f) shift 2 ;;
    --*) shift ;;
    *) path="$1"; shift ;;
  esac
done
case "$path" in
  */statuses/*) exit 0 ;;
  */actions/runs/*/jobs*) doc='{"jobs": [{"conclusion": "success"}]}' ;;
  */pulls/*/files*) doc=$(jq '.pr_files' "$STUB_API") ;;
  */pulls/*) doc=$(jq '.pr' "$STUB_API") ;;
  */issues/*/comments*) doc=$(jq '.comments' "$STUB_API") ;;
  */commits/*) doc=$(jq '.commit' "$STUB_API") ;;
  *) echo "unexpected gh api $path" >&2; exit 1 ;;
esac
jq -r "$filter" <<<"$doc"
"""


def _env(tmp_path, api):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "api.json").write_text(json.dumps(api))
    (tmp_path / "out").touch()
    (tmp_path / "posted").touch()
    return {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "STUB_API": str(tmp_path / "api.json"),
        "STUB_POSTED": str(tmp_path / "posted"),
        "RUN_ID": "7",
        "RUN_SHA": api["pr"]["head"]["sha"],
    }


def _api(message, commit_files, pr_files=("src/a.py", "tests/test_a.py"), bodies=()):
    return {
        "pr": {"draft": False, "head": {"sha": HEAD}, "labels": []},
        "pr_files": [{"filename": f} for f in pr_files],
        "comments": [{"user": {"login": "claude[bot]"}, "body": b} for b in bodies],
        "commit": {
            "sha": HEAD,
            "commit": {"message": message},
            "author": {"login": "github-actions[bot]"},
            "parents": [{"sha": OLD}],
            "files": [{"filename": f} for f in commit_files],
        },
    }


def _real_commit(tmp_path, commit):
    files = commit["files"]
    return make_commit(
        tmp_path,
        commit["commit"]["message"],
        write=[f["filename"] for f in files if f.get("status") not in ("removed", "renamed")],
        delete=[f["filename"] for f in files if f.get("status") == "removed"],
        rename=[
            (f["previous_filename"], f["filename"]) for f in files if f.get("status") == "renamed"
        ],
    )


def gate(tmp_path, api):
    repo, parent, head = _real_commit(tmp_path, api["commit"])
    real = {HEAD: head, OLD: parent}

    def swap(text, table):
        for a, b in table.items():
            text = text.replace(a, b)
        return text

    api = json.loads(swap(json.dumps(api), real))
    env = _env(tmp_path, api)
    subprocess.run(["bash", str(GATE), "57"], env=env, cwd=repo, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    back = {b: a for a, b in real.items()}
    lines = (tmp_path / "out").read_text().splitlines()
    return {k: swap(v, back) for k, v in (line.split("=", 1) for line in lines)}


def verdict(tmp_path, bodies, outcome):
    env = _env(tmp_path, _api("feat: x\n", ["src/a.py"], bodies=bodies))
    subprocess.run(["bash", str(VERDICT), "57", HEAD, outcome], env=env, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    args = [a for a in (tmp_path / "posted").read_text().split("\0") if a]
    return args[args.index("--body") + 1] if args else None


def carried(tmp_path, bodies):
    got = gate(tmp_path, _api(OWN_SUBJECT, ["tests/test_a.py"], bodies=bodies))
    assert got["test_action"] == "carry"
    return got["carry_test"]


def carry_comment(tmp_path, bodies):
    got = gate(tmp_path, _api(OWN_SUBJECT, ["tests/test_a.py"], bodies=bodies))
    return (
        f"FUNCTIONAL-TEST: {got['carry_test']} (carried over from {got['carry_from']}: "
        f"{got['carry_why']})\n<!-- tested-sha: {got['head']} -->"
    )


def test_testers_own_commit_with_only_tests_is_own_head(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"]
    got = gate(tmp_path, _api(OWN_SUBJECT, ["tests/test_functional_issue56.py"], bodies=bodies))
    assert got["own_head"] == "true"


@pytest.mark.parametrize(
    "commit_files",
    [
        ["src/moonlight_control/agent/app.py"],
        ["tests/test_x.py", "scripts/ci/pr-gate.sh"],
        [".github/workflows/functional-test.yml"],
    ],
)
def test_tester_subject_on_a_commit_that_changes_code_is_still_tested(tmp_path, commit_files):
    got = gate(tmp_path, _api(OWN_SUBJECT, commit_files))
    assert got["own_head"] == "false"
    assert got["tested"] == "false"


def test_new_head_after_real_verdict_is_tested_again(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"]
    got = gate(tmp_path, _api("fix: address review\n", ["src/a.py"], bodies=bodies))
    assert got["tested"] == "false"
    assert got["own_head"] == "false"


def test_carry_over_ignores_verdict_words_quoted_in_other_comments(tmp_path):
    bodies = [
        f"| c | FAIL |\nFUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {OLD} -->",
        "REVIEW: REQUEST_CHANGES\nMerge needs FUNCTIONAL-TEST: PASS first.\n<!-- reviewed-sha: "
        + OLD
        + " -->",
    ]
    assert carried(tmp_path, bodies) == "FAIL"


def test_carry_over_ignores_a_human_saying_pass(tmp_path):
    bodies = [
        f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {OLD} -->",
        "Can we get FUNCTIONAL-TEST: PASS on this today?",
    ]
    assert carried(tmp_path, bodies) == "FAIL"


def test_fallback_comment_does_not_satisfy_the_gate_or_itself(tmp_path):
    first = verdict(tmp_path, [], "failure")
    assert first.startswith("FUNCTIONAL-TEST: INFRA")
    rerun = tmp_path / "rerun"
    rerun.mkdir()
    assert gate(rerun, _api("feat: x\n", ["src/a.py"], bodies=[first]))["tested"] == "false"


def test_carry_over_comment_satisfies_the_gate_so_no_loop(tmp_path):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"]
    first = tmp_path / "first"
    first.mkdir()
    comment = carry_comment(first, bodies)
    again = tmp_path / "again"
    again.mkdir()
    got = gate(again, _api(OWN_SUBJECT, ["tests/test_a.py"], bodies=[*bodies, comment]))
    assert got["tested"] == "true"


def _own_commit_with(tmp_path, files):
    api = _api(OWN_SUBJECT, [], bodies=[f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {OLD} -->"])
    api["commit"]["files"] = files
    return gate(tmp_path, api)


def test_own_head_true_for_a_genuine_tests_only_commit_after_a_tested_parent(tmp_path):
    got = _own_commit_with(tmp_path, [{"filename": "tests/test_a.py", "status": "added"}])
    assert got["own_head"] == "true"
    assert got["parent"] == OLD


def test_moving_application_code_into_tests_is_not_a_tests_only_commit(tmp_path):
    files = [
        {
            "filename": "tests/agent_app.py",
            "previous_filename": "src/moonlight_control/agent/app.py",
            "status": "renamed",
        }
    ]
    assert _own_commit_with(tmp_path, files)["own_head"] == "false"


def test_deleting_application_code_is_not_a_tests_only_commit(tmp_path):
    files = [
        {"filename": "tests/test_a.py", "status": "modified"},
        {"filename": "src/moonlight_control/safety/estop.py", "status": "removed"},
    ]
    assert _own_commit_with(tmp_path, files)["own_head"] == "false"


def test_verdict_line_inside_a_quote_does_not_mark_the_head_tested(tmp_path):
    bodies = [f"> FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"]
    assert gate(tmp_path, _api("fix: x\n", ["src/a.py"], bodies=bodies))["tested"] == "false"


def test_carry_over_uses_the_parent_verdict_not_a_later_one(tmp_path):
    other = "2" * 40
    bodies = [
        f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {OLD} -->",
        f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {other} -->",
    ]
    assert carried(tmp_path, bodies) == "FAIL"
