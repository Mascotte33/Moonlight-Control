import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "pr-gate.sh"

GH_STUB = """#!/usr/bin/env bash
case "$*" in
  *"/files"*) cat "$STUB_FILES" ;;
  *"/comments"*) cat "$STUB_COMMENTS" ;;
  *"/commits/"*) cat "$STUB_COMMIT" ;;
  *) cat "$STUB_INFO" ;;
esac
"""


def run_gate(tmp_path, files, comments="", labels=(), draft=False, message="feat: x\n"):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    info = tmp_path / "info.json"
    info.write_text(
        json.dumps(
            {"draft": draft, "head": {"sha": "a" * 40}, "labels": [{"name": n} for n in labels]}
        )
    )
    (tmp_path / "files").write_text("\n".join(files) + "\n")
    (tmp_path / "comments").write_text(comments)
    (tmp_path / "commit").write_text(message)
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
    }
    subprocess.run(["bash", str(SCRIPT), "1"], env=env, check=True)  # noqa: S603, S607 - fixed script path, stubbed gh
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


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
    comments = f"x reviewed-sha: {'1' * 40}\nreviewed-sha: {'2' * 40}\n"
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["since"] == "2" * 40
    assert got["head"] == "a" * 40


def test_risk_and_draft(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], labels=["safety-critical"], draft=True)
    assert got["risk"] == "high"
    assert got["draft"] == "true"


def test_new_head_has_no_verdict_yet(tmp_path):
    comments = f"REVIEW: APPROVE\n<!-- reviewed-sha: {'1' * 40} -->\ntested-sha: {'1' * 40}\n"
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["reviewed"] == "false"
    assert got["tested"] == "false"
    assert got["own_head"] == "false"


def test_head_with_verdicts_is_not_run_again(tmp_path):
    comments = f"REVIEW: APPROVE\n<!-- reviewed-sha: {'a' * 40} -->\n"
    comments += f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {'a' * 40} -->\n"
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert got["reviewed"] == "true"
    assert got["tested"] == "true"


def test_fallback_fail_does_not_block_a_rerun(tmp_path):
    comments = f"FUNCTIONAL-TEST: FAIL (no verdict)\n<!-- tester-fallback-sha: {'a' * 40} -->\n"
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["tested"] == "false"


@pytest.mark.parametrize(
    "message,own",
    [
        ("test: functional coverage for #56\n\nbody\n", "true"),
        ("fix: address review\n\ntest: functional coverage for #56\n", "false"),
        ("feat: x\n", "false"),
    ],
)
def test_own_head_marks_the_testers_own_commit(tmp_path, message, own):
    assert run_gate(tmp_path, ["src/a.py"], message=message)["own_head"] == own
