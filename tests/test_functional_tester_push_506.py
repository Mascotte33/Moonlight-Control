import os
import subprocess

import pytest
from test_functional_tester_push_391 import bare_git
from test_pr_gate_functional import run_gate
from test_tester_push import SUBJECT, add_test, git, push, repo_at_tested_head, stage


def commit_and_gate(tmp_path, repo, head, commit_first=True):
    if commit_first:
        git(repo, "commit", "-q", "-m", SUBJECT)
    commit = git(repo, "rev-parse", "HEAD")
    (tmp_path / "gate").mkdir()
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    return run_gate(tmp_path / "gate", ["src/a.py"], [verdict], made=(repo, head, commit))


def remote_head(bare):
    return bare_git(bare, "rev-parse", "refs/heads/feature")


@pytest.mark.parametrize("quote_path", ["true", "false"])
@pytest.mark.parametrize(
    "path,is_test",
    [
        ("x\ntests/a.py", False),
        ("x\n.github/tests/a.py", True),
        (" .github/tests/é.py", True),
        (".é/tests/a.py", False),
        ('"tests/a.py', False),
        ('tests"/a.py', False),
        ("é/tests/ü.py", True),
    ],
    ids=[
        "newline-before-tests",
        "newline-before-dot",
        "space-before-dot",
        "non-ascii-dot-dir",
        "leading-quote",
        "quote-in-dir-name",
        "non-ascii-dirs",
    ],
)
def test_lookalike_paths_are_judged_by_their_real_name(tmp_path, path, is_test, quote_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    git(repo, "config", "core.quotePath", quote_path)
    add_test(repo, "test_first.py")
    stage(repo, path)
    done = push(repo, head)
    assert (done.returncode == 0) == is_test, done.stderr
    assert (remote_head(bare) != head) == is_test
    if not is_test:
        assert "nothing pushed: not a test file" in done.stderr
        assert path in done.stderr
    got = commit_and_gate(tmp_path, repo, head, commit_first=not is_test)
    assert got["own_commit"] == ("true" if is_test else "false")


@pytest.mark.parametrize("locale", ["C", "C.UTF-8"])
@pytest.mark.parametrize(
    "path,is_test",
    [(b"tests/a\xff.py", True), (b".github/tests/a\xff.py", False), (b".\xff/tests/a.py", False)],
    ids=["test", "github", "dot-dir"],
)
def test_bytes_that_are_not_utf8_never_slip_a_dot_directory_through(
    tmp_path, monkeypatch, path, is_test, locale
):
    monkeypatch.setenv("LC_ALL", locale)
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    target = os.path.join(os.fsencode(repo), path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(b"x\n")
    subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        ["git", "-C", str(repo), "add", "--", path],  # noqa: S607 - git from PATH
        check=True,
    )
    done = subprocess.run(  # noqa: S603 - the repo's own script in a temp repo
        ["bash", str(push.__globals__["SCRIPT"])],  # noqa: S607 - bash from PATH
        cwd=repo,
        env={**os.environ, "TESTER_HEAD": head, "TESTER_BRANCH": "feature", "TESTER_ISSUE": "383"},
        capture_output=True,
    )
    assert (done.returncode == 0) == is_test, done.stderr
    assert (remote_head(bare) != head) == is_test
    if not is_test:
        assert b"nothing pushed: not a test file" in done.stderr
    got = commit_and_gate(tmp_path, repo, head, commit_first=not is_test)
    assert got["own_commit"] == ("true" if is_test else "false")


def test_a_quoted_path_last_in_the_list_blocks_the_push_and_the_carry(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    stage(repo, "tests/é.py")
    stage(repo, 'zz/a"b.py')
    done = push(repo, head)
    assert done.returncode == 1
    assert done.stderr.rstrip().endswith('unstage with git restore --staged: zz/a"b.py')
    assert remote_head(bare) == head
    assert commit_and_gate(tmp_path, repo, head)["own_commit"] == "false"


def test_deleting_a_quoted_dot_directory_file_is_refused_and_not_carried(tmp_path):
    repo, bare, _ = repo_at_tested_head(tmp_path)
    stage(repo, ".github/tests/é.py")
    git(repo, "commit", "-q", "-m", "feat: hidden")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feature")
    head = git(repo, "rev-parse", "HEAD")
    add_test(repo, "test_first.py")
    git(repo, "rm", "-q", ".github/tests/é.py")
    done = push(repo, head)
    assert done.returncode == 1
    assert "not a test file" in done.stderr
    assert ".github/tests/é.py" in done.stderr
    assert remote_head(bare) == head
    assert commit_and_gate(tmp_path, repo, head)["own_commit"] == "false"
