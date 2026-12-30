import os
import re
import subprocess

import pytest
from test_pr_gate_functional import TESTER, run_gate
from test_tester_push import (
    SCRIPT,
    SUBJECT,
    add_test,
    agent_steps,
    git,
    push,
    repo_at_tested_head,
    run_setup,
)


def bare_git(bare, *args):
    return subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        ["git", "--git-dir", str(bare), *args],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_script_settings_match_what_the_setup_step_exports(tmp_path):
    done, env_file = run_setup(tmp_path, """echo '{"head": {"ref": "x"}, "body": ""}'""")
    assert done.returncode == 0, done.stderr
    exported = {line.split("=", 1)[0] for line in env_file.read_text().splitlines()}
    assert exported == set(re.findall(r"\$\{(\w+):\?\}", SCRIPT.read_text()))


def test_allow_rule_and_prompt_name_the_file_the_setup_step_writes(tmp_path):
    done, _ = run_setup(tmp_path, """echo '{"head": {"ref": "x"}, "body": ""}'""")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "tester-push.sh").is_file()
    wanted = "bash ${{ runner.temp }}/tester-push.sh"
    for step in agent_steps():
        args = step["with"]["claude_args"]
        allowed = args.split("--allowedTools", 1)[1].split("--disallowedTools", 1)[0]
        assert f"Bash({wanted})" in allowed
        assert f"`{wanted}`" in step["with"]["prompt"]
        denied = args.split("--disallowedTools", 1)[1]
        assert "Bash(git -c *)" in denied and "Bash(git -C *)" in denied


def test_only_staged_work_is_pushed(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    (repo / "tests" / "test_untracked.py").write_text("u\n")
    (repo / "src" / "a.py").write_text("unstaged edit\n")
    done = push(repo, head)
    assert done.returncode == 0, done.stderr
    changed = bare_git(bare, "diff", "--name-only", head, "refs/heads/feature")
    assert changed.splitlines() == ["tests/test_first.py"]


@pytest.mark.parametrize(
    "extra,author,carried",
    [
        (None, TESTER, True),
        ("src/a.py", TESTER, False),
        (None, "someone-else", False),
    ],
    ids=["tests-only-trusted", "code-change", "untrusted-author"],
)
def test_fixed_subject_does_not_relax_the_other_gate_conditions(tmp_path, extra, author, carried):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    if extra:
        (repo / extra).write_text("edited by the tester\n")
        git(repo, "add", extra)
    done = push(repo, head, PATH=os.environ["PATH"])
    if extra:
        assert done.returncode != 0
        assert bare_git(bare, "rev-parse", "refs/heads/feature") == head
        git(repo, "commit", "-q", "-m", SUBJECT)
        git(repo, "push", "-q", "origin", "HEAD:refs/heads/feature")
    else:
        assert done.returncode == 0, done.stderr
    pushed = bare_git(bare, "rev-parse", "refs/heads/feature")
    assert bare_git(bare, "log", "-1", "--format=%s", pushed) == SUBJECT
    (tmp_path / "gate").mkdir()
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    got = run_gate(
        tmp_path / "gate",
        ["src/a.py"],
        [verdict],
        made=(repo, head, pushed),
        author=author,
    )
    assert (got["own_commit"] == "true") is carried
    assert (got["test_action"] == "carry") is carried
