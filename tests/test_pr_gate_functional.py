import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from git_commit_repo import make_commit, make_main_merge

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "pr-gate.sh"
HEAD = "a" * 40
PARENT = "p" * 40
TESTER = "github-actions[bot]"


@pytest.fixture(autouse=True)
def require_gate_tools():
    missing = [tool for tool in ("jq", "git", "bash") if shutil.which(tool) is None]
    if missing:
        pytest.fail(f"pr-gate.sh needs {', '.join(missing)} on PATH; install it on this machine")


GH_STUB = """#!/usr/bin/env bash
filter=""
prev=""
for a in "$@"; do
  [ "$prev" = "--jq" ] && filter="$a"
  prev="$a"
done
case "$*" in
  *"/jobs"*) f="$STUB_JOBS" ;;
  *"/files"*) f="$STUB_FILES" ;;
  *"/comments"*) f="$STUB_COMMENTS" ;;
  *"/commits/"*) f="$STUB_COMMIT" ;;
  *) f="$STUB_INFO" ;;
esac
if [ -n "$filter" ]; then jq -r "$filter" "$f"; else cat "$f"; fi
"""


def _comment(c):
    login, body = c if isinstance(c, tuple) else ("claude[bot]", c)
    return {"user": {"login": login}, "body": body}


def run_gate(
    tmp_path,
    files,
    comments=(),
    labels=(),
    draft=False,
    message="feat: x\n",
    author=TESTER,
    write=("tests/test_x.py",),
    delete=(),
    rename=(),
    merge=False,
    made=None,
    actor="",
    run_sha=HEAD,
    jobs=("success",),
):
    repo, parent, head = made or make_commit(tmp_path, message, write, delete, rename, merge)
    real = {HEAD: head, PARENT: parent}
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    info = tmp_path / "info.json"
    info.write_text(
        json.dumps({"draft": draft, "head": {"sha": head}, "labels": [{"name": n} for n in labels]})
    )
    (tmp_path / "files").write_text(json.dumps([{"filename": f} for f in files]))
    comments = [_comment(c) for c in comments]
    for c in comments:
        for token, sha in real.items():
            c["body"] = c["body"].replace(token, sha)
    (tmp_path / "comments").write_text(json.dumps(comments))
    (tmp_path / "commit").write_text(json.dumps({"author": {"login": author} if author else None}))
    (tmp_path / "jobs").write_text(json.dumps({"jobs": [{"conclusion": c} for c in jobs]}))
    out = tmp_path / "out"
    out.touch()
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_OUTPUT": str(out),
        "STUB_FILES": str(tmp_path / "files"),
        "STUB_COMMENTS": str(tmp_path / "comments"),
        "STUB_INFO": str(info),
        "STUB_COMMIT": str(tmp_path / "commit"),
        "ACTOR": actor,
        "STUB_JOBS": str(tmp_path / "jobs"),
        "RUN_ID": "7" if run_sha else "",
        "RUN_SHA": real.get(run_sha, run_sha),
    }
    subprocess.run(["bash", str(SCRIPT), "1"], env=env, cwd=repo, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    back = {sha: token for token, sha in real.items()}
    return {
        k: back.get(v, v) for k, v in (line.split("=", 1) for line in out.read_text().splitlines())
    }


@pytest.mark.parametrize(
    "files,testable",
    [
        ([".github/workflows/ci.yml"], "true"),
        ([".github/workflows/ci.yml", "docs/plan.md"], "true"),
        (["docs/plan.md", "README.md", ".claude/agents/lead.md"], "false"),
        (["scripts/ci/pr-gate.sh"], "true"),
    ],
)
def test_testable_classification(tmp_path, files, testable):
    assert run_gate(tmp_path, files)["testable"] == testable


def test_since_uses_last_reviewed_sha(tmp_path):
    comments = [f"x reviewed-sha: {'1' * 40}\nreviewed-sha: {'2' * 40}\n"]
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["since"] == "2" * 40
    assert got["head"] == HEAD


def test_since_ignores_untrusted_commenters(tmp_path):
    comments = [f"reviewed-sha: {'1' * 40}", ("someone", f"reviewed-sha: {'2' * 40}")]
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["since"] == "1" * 40


def test_risk_and_draft(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], labels=["safety-critical"], draft=True)
    assert got["risk"] == "high"
    assert got["draft"] == "true"


@pytest.mark.parametrize(
    "run_sha,jobs,green",
    [
        (HEAD, ("success", "skipped"), "true"),
        (HEAD, ("skipped", "skipped", "skipped"), "false"),
        (HEAD, (), "false"),
        ("b" * 40, ("success",), "false"),
        ("", ("success",), "false"),
    ],
    ids=["ready-run", "draft-run-all-skipped", "no-jobs", "older-head", "no-run"],
)
def test_ci_green_only_when_the_triggering_run_is_for_the_head_and_a_job_passed(
    tmp_path, run_sha, jobs, green
):
    assert run_gate(tmp_path, ["src/a.py"], run_sha=run_sha, jobs=jobs)["ci_green"] == green


def test_new_head_has_no_verdict_yet(tmp_path):
    comments = [
        f"REVIEW: APPROVE\n<!-- reviewed-sha: {'1' * 40} -->",
        f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {'1' * 40} -->",
    ]
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["reviewed"] == "false"
    assert got["tested"] == "false"
    assert got["own_head"] == "false"


@pytest.mark.parametrize("login", ["claude[bot]", "github-actions[bot]"])
def test_head_with_verdicts_is_not_run_again(tmp_path, login):
    comments = [
        (login, f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->"),
        (login, f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"),
    ]
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["reviewed"] == "true"
    assert got["tested"] == "true"


@pytest.mark.parametrize(
    "comment",
    [
        (
            "Mascotte33",
            f"REVIEW: APPROVE\nFUNCTIONAL-TEST: PASS\nreviewed-sha: {HEAD} tested-sha: {HEAD}",
        ),
        f"> quoted REVIEW: APPROVE FUNCTIONAL-TEST: PASS reviewed-sha: {HEAD} tested-sha: {HEAD}",
        f"no verdict here reviewed-sha: {HEAD} tested-sha: {HEAD}",
    ],
    ids=["untrusted-author", "quoted-verdict", "marker-only"],
)
def test_untrusted_or_unanchored_comments_cannot_suppress_a_run(tmp_path, comment):
    got = run_gate(tmp_path, ["src/a.py"], comments=[comment])
    assert got["reviewed"] == "false"
    assert got["tested"] == "false"


def test_fallback_fail_does_not_block_a_rerun(tmp_path):
    comments = [f"FUNCTIONAL-TEST: FAIL (no verdict)\n<!-- tester-fallback-sha: {HEAD} -->"]
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["tested"] == "false"


OWN = "test: functional coverage for #56\n\nbody\n"
PARENT_TESTED = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->"]


@pytest.mark.parametrize("author", ["github-actions[bot]", "claude[bot]"])
def test_own_head_marks_the_testers_own_test_commit(tmp_path, author):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=OWN, author=author)
    assert got["own_head"] == "true"
    assert got["parent"] == PARENT


def test_own_head_covers_renames_and_deletes_inside_tests(tmp_path):
    got = run_gate(
        tmp_path,
        ["src/a.py"],
        PARENT_TESTED,
        message=OWN,
        write=("tests/test_x.py",),
        rename=(("tests/test_a.py", "tests/test_b.py"),),
    )
    assert got["own_head"] == "true"


def test_own_head_is_false_when_the_head_is_not_in_the_checkout(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=OWN)
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)  # noqa: S603, S607 - fixed argv
    assert got["own_head"] == "true"
    info = json.loads((tmp_path / "info.json").read_text())
    out = tmp_path / "out2"
    out.touch()
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_OUTPUT": str(out),
        "STUB_FILES": str(tmp_path / "files"),
        "STUB_COMMENTS": str(tmp_path / "comments"),
        "STUB_INFO": str(tmp_path / "info.json"),
        "STUB_COMMIT": str(tmp_path / "commit"),
    }
    subprocess.run(["bash", str(SCRIPT), "1"], env=env, cwd=other, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    got = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert got["head"] == info["head"]["sha"]
    assert got["own_head"] == "false"
    assert got["parent"] == ""


@pytest.mark.parametrize(
    "kwargs",
    [
        {"message": "fix: address review\n\ntest: functional coverage for #56\n"},
        {"message": "feat: x\n"},
        {"author": "Mascotte33"},
        {"author": "mlc-builder[bot]"},
        {"author": None},
        {"write": ("tests/test_x.py", "src/a.py")},
        {"write": ("src/a.py",)},
        {"write": ()},
        {"write": ("tests/test_x.py",), "delete": ("src/moonlight_control/safety/estop.py",)},
        {"write": (), "rename": (("src/moonlight_control/agent/app.py", "tests/agent_app.py"),)},
        {
            "write": ("tests/test_x.py",),
            "rename": ((".github/workflows/functional-test.yml", "tests/wf.yml"),),
        },
        {"merge": True},
        {"comments": ()},
        {"comments": [f"FUNCTIONAL-TEST: FAIL\n<!-- tester-fallback-sha: {PARENT} -->"]},
        {"comments": [("Mascotte33", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->")]},
    ],
    ids=[
        "subject-not-first-line",
        "other-subject",
        "human-author",
        "builder-bot-author",
        "no-github-author",
        "touches-src-too",
        "src-only",
        "no-files",
        "deletes-src",
        "renames-src-into-tests",
        "renames-workflow-into-tests",
        "merge-commit",
        "parent-untested",
        "parent-only-fallback",
        "parent-verdict-untrusted",
    ],
)
def test_own_head_is_false_unless_every_condition_holds(tmp_path, kwargs):
    args = {"message": OWN, "comments": PARENT_TESTED, **kwargs}
    assert run_gate(tmp_path, ["src/a.py"], **args)["own_head"] == "false"


PARENT_JUDGED = [
    f"REVIEW: APPROVE\n<!-- reviewed-sha: {PARENT} -->",
    f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->",
]


def test_merge_of_main_carries_the_verdicts_of_the_prs_own_head(tmp_path):
    made = make_main_merge(tmp_path)
    got = run_gate(tmp_path, ["src/a.py"], PARENT_JUDGED, made=made)
    assert got["carry_from"] == PARENT
    assert got["carry_review"] == "APPROVE"
    assert got["carry_test"] == "PASS"


@pytest.mark.parametrize(
    "kwargs,comments",
    [
        ({"edit_merge": True}, PARENT_JUDGED),
        ({"main_ref": False}, PARENT_JUDGED),
        ({}, [("Mascotte33", c) for c in PARENT_JUDGED]),
        ({}, [f"FUNCTIONAL-TEST: FAIL\n<!-- tester-fallback-sha: {PARENT} -->"]),
    ],
    ids=["merge-changes-the-patch", "merged-branch-not-main", "untrusted", "fallback-only"],
)
def test_no_carry_unless_the_merge_only_brings_main(tmp_path, kwargs, comments):
    made = make_main_merge(tmp_path, **kwargs)
    got = run_gate(tmp_path, ["src/a.py"], comments, made=made)
    assert got["carry_review"] == ""
    assert got["carry_test"] == ""


def test_plain_commit_has_no_carry(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_JUDGED)
    assert got["carry_from"] == ""
    assert got["carry_review"] == ""


@pytest.mark.parametrize(
    "write",
    [
        ("infra/ansible/tests/x.py",),
        ("infra/ansible/tests/x.py", "tests/test_y.py"),
        ("infra/ansible/roles/base/tests/verify.yml",),
    ],
    ids=["ansible-tests", "two-tests-dirs", "role-tests"],
)
def test_own_head_accepts_a_tests_directory_anywhere(tmp_path, write):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=OWN, write=write)
    assert got["own_head"] == "true"


@pytest.mark.parametrize(
    "write",
    [
        ("infra/ansible/tests/x.py", "infra/ansible/roles/base/tasks/main.yml"),
        ("infra/ansible/tests/x.py", "src/a.py"),
        ("infra/ansible/tests_x.py",),
        ("infra/ansible/mytests/x.py",),
        (".github/tests/x.yml",),
        (".claude/tests/x.md",),
    ],
    ids=[
        "test-and-role",
        "test-and-src",
        "tests-prefix-file",
        "suffix-dir",
        "github-dot-dir",
        "claude-dot-dir",
    ],
)
def test_own_head_is_false_when_any_path_is_outside_a_tests_directory(tmp_path, write):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=OWN, write=write)
    assert got["own_head"] == "false"


@pytest.mark.parametrize(
    "actor,message,bot_head",
    [
        ("claude[bot]", "feat: x\n", "true"),
        ("github-actions[bot]", "feat: x\n", "true"),
        ("claude[bot]", OWN, "false"),
        ("Mascotte33", "feat: x\n", "false"),
        ("", "feat: x\n", "false"),
    ],
    ids=["claude-bot", "actions-bot", "own-head", "human", "no-actor"],
)
def test_bot_head_marks_bot_pushed_heads_that_are_not_the_testers_own(
    tmp_path, actor, message, bot_head
):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=message, actor=actor)
    assert got["bot_head"] == bot_head
