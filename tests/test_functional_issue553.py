import json
import runpy
import shutil
import subprocess
import sys

import pytest
from test_issue_text import CI, ISSUE_482, JOBS, PR_533, run_step, text_step
from workflow_steps import fires, steps

ACTION = {"functional-test": "test_action", "review": "review_action"}
FROM_MAIN = "git show origin/${{ github.event.repository.default_branch }}:scripts/ci/"
BOT_ISSUE = {
    **ISSUE_482,
    "author_association": "NONE",
    "user": {"login": "github-actions[bot]", "type": "Bot"},
}


def run_copy(tmp_path, issue, scripts=("issue-text.py", "issue-link.py", "verdict.py")):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for script in scripts:
        shutil.copy(CI / script, tmp_path)
    (tmp_path / "pulls.json").write_text(json.dumps(PR_533))
    (tmp_path / "issues.json").write_text(json.dumps(issue))
    cat = shutil.which("cat")
    (bin_dir / "gh").write_text(
        f'#!/bin/sh\ncase "$2" in\n*/pulls/533) {cat} "{tmp_path}/pulls.json";;\n'
        f'*/issues/482) {cat} "{tmp_path}/issues.json";;\n*) exit 1;;\nesac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    out = tmp_path / "issue.md"
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-I", str(tmp_path / "issue-text.py"), "533", str(out)],
        env={"PATH": str(bin_dir), "GITHUB_REPOSITORY": "o/r"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return done, out.read_text()


@JOBS
def test_the_gate_puts_the_trusted_list_next_to_the_script_from_the_default_branch(name):
    todo = steps(name)
    gate = next(i for i, s in enumerate(todo) if s.get("id") == "gate")
    text = todo.index(text_step(name))
    wanted = f'{FROM_MAIN}verdict.py > "$RUNNER_TEMP/verdict.py"'
    writers = [i for i, s in enumerate(todo[:text]) if wanted in s.get("run", "")]
    assert writers and min(writers) <= gate < text
    assert all("if" not in todo[i] for i in writers)
    assert fires(todo[text], ACTION[name], "agent")


@JOBS
def test_both_scripts_of_the_step_come_from_the_default_branch(name):
    run = text_step(name)["run"]
    for script in ("issue-link.py", "issue-text.py"):
        assert f'{FROM_MAIN}{script} > "$RUNNER_TEMP/{script}"' in run
    assert run.count("git show ") == 2


def test_without_the_trusted_list_a_bot_issue_is_withheld(tmp_path):
    done, text = run_copy(tmp_path, BOT_ISSUE, scripts=("issue-text.py", "issue-link.py"))
    assert done.returncode == 0, done.stderr
    assert text == "Issue text not available: cannot read issue #482 (FileNotFoundError)\n"


def test_without_the_trusted_list_the_owners_issue_is_still_passed_on(tmp_path):
    done, text = run_copy(tmp_path, ISSUE_482, scripts=("issue-text.py", "issue-link.py"))
    assert done.stdout == "read issue #482 for PR #533\n", done.stderr
    assert ISSUE_482["body"] in text


@pytest.mark.parametrize(
    "login", ["claude[bot] ", "Claude[bot]", "github-actions", "xclaude[bot]", ["claude[bot]"]]
)
def test_a_login_that_only_looks_like_a_trusted_bot_is_refused(tmp_path, login):
    done, text = run_copy(tmp_path, {**BOT_ISSUE, "user": {"login": login}})
    assert done.returncode == 0, done.stderr
    assert text == (
        "Issue text not available: issue #482 was not written by the owner or a trusted bot\n"
    )


def test_an_outside_authors_pull_request_shows_no_text(tmp_path):
    outside = {**ISSUE_482, "author_association": "NONE", "user": {"login": "x"}}
    done, text = run_copy(tmp_path, {**outside, "pull_request": None})
    assert text == "Issue text not available: #482 is a pull request, not an issue\n"
    assert ISSUE_482["title"] not in done.stdout + done.stderr + text


@pytest.mark.parametrize(
    "stderr,shown",
    [
        ("gh: Not Found (HTTP 404)", "CalledProcessError, HTTP 404"),
        ("gh: Bad credentials (HTTP 401)\ngh: again (HTTP 500)", "CalledProcessError, HTTP 401"),
        ("error connecting to api.github.com", "CalledProcessError"),
        ("HTTP 4031 XHTTP 403 HTTP abc", "CalledProcessError"),
        ("", "CalledProcessError"),
    ],
)
def test_only_the_code_is_taken_from_the_error_text(tmp_path, stderr, shown):
    (tmp_path / "said").write_text(stderr)
    done, text = run_step(tmp_path, "review", gh=f'cat "{tmp_path}/said" >&2; exit 1')
    assert text == f"Issue text not available: cannot read PR #533 ({shown})\n"
    assert done.stdout == (
        f"::warning::cannot read PR #533 ({shown}), the agent runs without the issue text\n"
    )


def test_a_timeout_reports_its_reason_with_and_without_error_text():
    reason = runpy.run_path(str(CI / "issue-text.py"))["reason"]
    assert reason(subprocess.TimeoutExpired("gh", 30)) == "TimeoutExpired"
    late = subprocess.TimeoutExpired("gh", 30, stderr=b"gh: slow (HTTP 502)")
    assert reason(late) == "TimeoutExpired, HTTP 502"
