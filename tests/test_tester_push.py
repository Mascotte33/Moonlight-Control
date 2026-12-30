import os
import shutil
import subprocess
from pathlib import Path

import pytest
from git_commit_repo import make_commit
from test_pr_gate_functional import run_gate
from workflow_steps import steps

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "tester-push.sh"
SEEN_ON_384 = "test: functional coverage for the non-blocking queue read (#383)"
SUBJECT = "test: functional coverage for #383"


def git(repo, *args):
    return subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        ["git", "-C", str(repo), *args],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def repo_at_tested_head(tmp_path):
    repo, _, head = make_commit(tmp_path, "feat: x", write=("src/a.py",))
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feature")
    return repo, bare, head


def add_test(repo, name):
    (repo / "tests" / name).write_text("new\n")
    git(repo, "add", f"tests/{name}")


def push(repo, head, **env):
    env = {"TESTER_HEAD": head, "TESTER_BRANCH": "feature", "TESTER_ISSUE": "383", **env}
    return subprocess.run(  # noqa: S603 - the repo's own script in a temp repo
        ["bash", str(SCRIPT)],  # noqa: S607 - bash from PATH
        cwd=repo,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("worded", [None, SEEN_ON_384], ids=["staged", "committed-as-on-384"])
def test_pushed_commit_is_one_the_gate_carries(tmp_path, worded):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    if worded:
        git(repo, "commit", "-q", "-m", worded)
        add_test(repo, "test_second.py")
    done = push(repo, head)
    assert done.returncode == 0, done.stderr
    pushed = git(bare, "rev-parse", "refs/heads/feature")
    assert git(bare, "log", "-1", "--format=%s", pushed) == SUBJECT
    assert git(bare, "rev-parse", f"{pushed}^") == head
    changed = git(bare, "diff", "--name-only", head, pushed).splitlines()
    assert "tests/test_first.py" in changed
    assert ("tests/test_second.py" in changed) == bool(worded)
    (tmp_path / "gate").mkdir()
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    got = run_gate(tmp_path / "gate", ["src/a.py"], [verdict], made=(repo, head, pushed))
    assert (got["own_commit"], got["test_action"], got["carry_test"]) == ("true", "carry", "PASS")


def stage(repo, path):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text("edited\n")
    git(repo, "add", path)


@pytest.mark.parametrize(
    "path,is_test",
    [
        ("tests/test_b.py", True),
        ("pkg/tests/test_b.py", True),
        ("src/a.py", False),
        ("src/tests_helper.py", False),
        ("contests/a.py", False),
        (".github/tests/a.py", False),
        (".tests/a.py", False),
        ("tests/é.py", True),
        (".github/tests/é.py", False),
        ('tests/a"b.py', True),
        ('.github/tests/a"b.py', False),
        ("tests/a\\b.py", True),
        (".github/tests/a\\b.py", False),
        ("tests/a\nb.py", True),
        (".github/tests/a\tb.py", False),
    ],
)
def test_script_refuses_exactly_what_the_gate_would_not_carry(tmp_path, path, is_test):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    stage(repo, path)
    git(repo, "commit", "-q", "-m", SUBJECT)
    commit = git(repo, "rev-parse", "HEAD")
    (tmp_path / "gate").mkdir()
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    got = run_gate(tmp_path / "gate", ["src/a.py"], [verdict], made=(repo, head, commit))
    assert got["own_commit"] == ("true" if is_test else "false")
    done = push(repo, head)
    assert (done.returncode == 0) == is_test, done.stderr
    pushed = git(bare, "rev-parse", "refs/heads/feature")
    assert (pushed != head) == is_test
    assert is_test or path in done.stderr


def break_git_diff(tmp_path, monkeypatch):
    stub = tmp_path / "broken" / "git"
    stub.parent.mkdir()
    stub.write_text(
        "#!/bin/sh\nif [ \"$1\" = diff ]; then printf 'tests/test_first.py\\0'; exit 128; fi\n"
        f'exec {shutil.which("git")} "$@"\n'
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")


def test_a_failed_listing_pushes_nothing(tmp_path, monkeypatch):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    break_git_diff(tmp_path, monkeypatch)
    assert push(repo, head).returncode == 128
    assert git(bare, "rev-parse", "refs/heads/feature") == head


def test_a_failed_listing_is_not_a_tests_only_head(tmp_path, monkeypatch):
    repo, _, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    git(repo, "commit", "-q", "-m", SUBJECT)
    commit = git(repo, "rev-parse", "HEAD")
    (tmp_path / "gate").mkdir()
    break_git_diff(tmp_path, monkeypatch)
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    got = run_gate(tmp_path / "gate", ["src/a.py"], [verdict], made=(repo, head, commit))
    assert (got["own_commit"], got["carry_test"]) == ("false", "")


@pytest.mark.parametrize("committed", [False, True], ids=["staged", "committed"])
def test_a_move_out_of_the_code_is_refused_and_can_be_fixed(tmp_path, committed):
    repo, bare, head = repo_at_tested_head(tmp_path)
    git(repo, "mv", "src/a.py", "tests/test_moved.py")
    if committed:
        git(repo, "commit", "-q", "-m", "test: move")
    done = push(repo, head)
    assert done.returncode != 0
    assert "src/a.py" in done.stderr
    assert git(bare, "rev-parse", "refs/heads/feature") == head
    git(repo, "restore", "--staged", "src/a.py")
    assert push(repo, head).returncode == 0
    changed = git(bare, "diff", "--no-renames", "--name-only", head, "refs/heads/feature")
    assert changed == "tests/test_moved.py"


def test_nothing_staged_pushes_nothing(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    assert push(repo, head).returncode != 0
    assert git(bare, "rev-parse", "refs/heads/feature") == head


@pytest.mark.parametrize("name", ["TESTER_HEAD", "TESTER_BRANCH", "TESTER_ISSUE"])
def test_missing_setting_changes_nothing(tmp_path, name):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    assert push(repo, head, **{name: ""}).returncode != 0
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(bare, "rev-parse", "refs/heads/feature") == head


def test_a_branch_that_moved_on_is_not_overwritten(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    (repo / "src" / "a.py").write_text("newer\n")
    git(repo, "commit", "-q", "-am", "feat: newer")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feature")
    newer = git(repo, "rev-parse", "HEAD")
    git(repo, "reset", "-q", "--hard", head)
    add_test(repo, "test_first.py")
    assert push(repo, head).returncode != 0
    assert git(bare, "rev-parse", "refs/heads/feature") == newer


def test_a_failed_push_can_be_run_again(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    assert push(repo, head).returncode != 0
    git(repo, "remote", "set-url", "origin", str(bare))
    done = push(repo, head)
    assert done.returncode == 0, done.stderr
    assert git(bare, "log", "-1", "--format=%s", "refs/heads/feature") == SUBJECT
    assert git(bare, "rev-parse", "refs/heads/feature^") == head


def agent_steps():
    return [s for s in steps("functional-test") if "claude-code-action" in s.get("uses", "")]


def test_both_tester_agents_can_only_push_through_the_script():
    found = agent_steps()
    assert len(found) == 2
    for step in found:
        args = step["with"]["claude_args"]
        prompt = step["with"]["prompt"]
        assert "Bash(bash ${{ runner.temp }}/tester-push.sh)" in args
        for denied in (
            "Bash(git commit *)",
            "Bash(git push)",
            "Bash(git push *)",
            "Bash(git -c *)",
            "Bash(git -C *)",
        ):
            assert denied in args.split("--disallowedTools", 1)[1]
        assert "bash ${{ runner.temp }}/tester-push.sh" in prompt
        assert "Never run `git commit` or `git push`" in prompt


def run_setup(tmp_path, gh):
    setup = next(s for s in steps("functional-test") if 'tester-push.sh"' in s.get("run", ""))
    assert steps("functional-test").index(setup) < steps("functional-test").index(agent_steps()[0])
    ci = SCRIPT.parent
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(f'#!/bin/sh\ncat "{ci}/${{2##*/}}"\n')
    (bin_dir / "gh").write_text(f"#!/bin/sh\n{gh}\n")
    for stub in bin_dir.iterdir():
        stub.chmod(0o755)
    env_file = tmp_path / "github_env"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_ENV": str(env_file),
        "GITHUB_REPOSITORY": "o/r",
        "PR": "97",
        "TESTED_HEAD": "abc",
        "HEAD_BRANCH": "feature",
    }
    run = setup["run"].replace("${{ github.event.repository.default_branch }}", "main")
    done = subprocess.run(  # noqa: S603 - the workflow's own step with stubbed git and gh
        ["bash", "-e", "-c", run],  # noqa: S607 - bash from PATH
        env=env,
        capture_output=True,
        text=True,
    )
    return done, env_file


@pytest.mark.parametrize(
    "info,issue",
    [
        ('{"head": {"ref": "claude/issue-383"}, "body": ""}', "383"),
        ('{"head": {"ref": "fix"}, "body": "Closes #384"}', "384"),
        ('{"head": {"ref": "fix"}, "body": null}', "97"),
    ],
    ids=["branch", "body", "pr-number"],
)
def test_setup_step_hands_the_script_its_settings(tmp_path, info, issue):
    done, env_file = run_setup(tmp_path, f"cat <<'EOF'\n{info}\nEOF")
    assert done.returncode == 0, done.stderr
    assert env_file.read_text().splitlines() == [
        "TESTER_HEAD=abc",
        "TESTER_BRANCH=feature",
        f"TESTER_ISSUE={issue}",
    ]
    assert (tmp_path / "tester-push.sh").read_text() == SCRIPT.read_text()


@pytest.mark.parametrize(
    "gh",
    ["exit 1", """echo '{"message": "Not Found"}'; exit 1""", "echo not-json"],
    ids=["no-output", "error-body", "bad-json"],
)
def test_setup_step_falls_back_to_the_pr_number_when_the_pr_cannot_be_read(tmp_path, gh):
    done, env_file = run_setup(tmp_path, gh)
    assert done.returncode == 0, done.stderr
    assert "::warning::cannot read PR #97" in done.stdout
    assert env_file.read_text().splitlines()[-1] == "TESTER_ISSUE=97"
