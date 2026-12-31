import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from test_issue_text import CI, ISSUE_482, JOBS, agents, run_step, text_step
from workflow_steps import job

HOSTILE_PR = {
    "head": {"ref": "fix/$(touch pwned)"},
    "body": "::error::boo\n::add-mask::x\nCloses #482; $(touch pwned)\n::stop-commands::y",
}


def run_script(tmp_path, gh=None, **env):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if gh:
        (bin_dir / "gh").write_text(f"#!/bin/sh\n{gh}\n")
        (bin_dir / "gh").chmod(0o755)
    out = tmp_path / "issue.md"
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-I", str(CI / "issue-text.py"), "533", str(out)],
        env={"PATH": str(bin_dir), **env},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return done, out.read_text()


@JOBS
def test_issue_is_found_by_the_closing_keyword_and_pr_text_stays_out_of_the_log(tmp_path, name):
    done, text = run_step(tmp_path, name, pr=HOSTILE_PR)
    assert (done.returncode, done.stdout, done.stderr) == (0, "read issue #482 for PR #533\n", "")
    assert text == f"Issue #482: {ISSUE_482['title']}\n\n{ISSUE_482['body']}\n"


@JOBS
def test_a_refused_issue_read_names_the_issue_and_hides_the_answer(tmp_path, name):
    refused = (
        'case "$2" in\n*/pulls/533) echo \'{"head": {"ref": "claude/issue-482"}}\';;\n'
        '*) echo "gh: ::error::Resource not accessible by integration (HTTP 403)" >&2; '
        "exit 1;;\nesac"
    )
    done, text = run_step(tmp_path, name, gh=refused)
    assert done.returncode == 0
    assert done.stderr == ""
    assert done.stdout == (
        "::warning::cannot read issue #482 (CalledProcessError, HTTP 403), "
        "the agent runs without the issue text\n"
    )
    assert text == (
        "Issue text not available: cannot read issue #482 (CalledProcessError, HTTP 403)\n"
    )


def test_gh_that_is_not_installed_is_reported(tmp_path):
    done, text = run_script(tmp_path, GITHUB_REPOSITORY="o/r")
    assert done.returncode == 0, done.stderr
    assert text == "Issue text not available: cannot read PR #533 (FileNotFoundError)\n"
    assert done.stdout.startswith("::warning::cannot read PR #533 (FileNotFoundError)")


def test_a_missing_repository_variable_is_reported(tmp_path):
    done, text = run_script(tmp_path, gh="echo '{}'")
    assert done.returncode == 0, done.stderr
    assert text == "Issue text not available: cannot read PR #533 (KeyError)\n"


def test_only_the_two_read_calls_are_made(tmp_path):
    calls = tmp_path / "calls"
    cat = shutil.which("cat")
    for key, answer in (("pulls", {"head": {"ref": "claude/issue-482"}}), ("issues", ISSUE_482)):
        (tmp_path / f"{key}.json").write_text(json.dumps(answer))
    gh = (
        f'echo "$*" >> "{calls}"\ncase "$2" in\n'
        f'*/pulls/*) {cat} "{tmp_path}/pulls.json";;\n*) {cat} "{tmp_path}/issues.json";;\nesac'
    )
    done, _ = run_script(tmp_path, gh=gh, GITHUB_REPOSITORY="o/r")
    assert done.returncode == 0, done.stderr
    assert calls.read_text().splitlines() == [
        "api repos/o/r/pulls/533",
        "api repos/o/r/issues/482",
    ]


@JOBS
def test_scripts_missing_on_the_default_branch_leave_no_half_written_file(tmp_path, name):
    git = tmp_path / "git"
    git.write_text('#!/bin/sh\necho "fatal: path does not exist" >&2\nexit 128\n')
    git.chmod(0o755)
    done = subprocess.run(  # noqa: S603 - the workflow's own step with a failing git
        [  # noqa: S607 - bash from PATH
            "bash",
            "-e",
            "-c",
            text_step(name)["run"].replace("${{ github.event.repository.default_branch }}", "main"),
        ],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_REPOSITORY": "o/r",
            "PR": "533",
        },
        capture_output=True,
        text=True,
    )
    assert done.returncode == 128
    assert "path does not exist" in done.stderr
    assert text_step(name)["continue-on-error"] is True
    assert not Path(tmp_path / "issue.md").exists()
    for agent in agents(name):
        prompt = " ".join(agent["with"]["prompt"].split())
        assert "If the file is missing or says the text is not available" in prompt
        assert "use the PR description instead" in prompt


@JOBS
def test_the_step_has_a_token_and_the_agents_get_no_issue_command(name):
    assert job(name)["env"].get("GH_TOKEN") == "${{ github.token }}"
    assert "env" not in text_step(name)
    for agent in agents(name):
        assert "gh issue" not in agent["with"]["claude_args"]
        assert "gh api" not in agent["with"]["claude_args"]
