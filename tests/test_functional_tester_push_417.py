import re

import pytest
from test_functional_tester_push_391 import bare_git
from test_pr_gate_functional import run_gate
from test_tester_push import (
    SCRIPT,
    add_test,
    git,
    push,
    repo_at_tested_head,
    run_setup,
    stage,
)

GATE = SCRIPT.parent / "pr-gate.sh"
PATH_RULE = re.compile(r'\[\[ "\$p" == \.\* \]\] \|\| \[\[ ! "\$p" =~ \S+ \]\]')


def test_script_and_gate_use_the_same_path_rule():
    in_script = PATH_RULE.findall(SCRIPT.read_text())
    in_gate = PATH_RULE.findall(GATE.read_text())
    assert len(in_script) == 1
    assert in_script == in_gate


@pytest.mark.parametrize(
    "path,is_test",
    [
        ("tests/with space.py", True),
        ("infra/ansible/tests/test_b.py", True),
        ("tests", False),
        ("tests/é.py", False),
        ("tests/a\nb.py", False),
        (".env", False),
    ],
    ids=["space", "nested", "file-named-tests", "non-ascii", "newline", "dotfile"],
)
def test_odd_paths_get_the_same_answer_from_script_and_gate(tmp_path, path, is_test):
    repo, bare, head = repo_at_tested_head(tmp_path)
    if path == "tests":
        git(repo, "rm", "-q", "-r", "tests")
        git(repo, "commit", "-q", "-m", "drop")
        git(repo, "push", "-q", "origin", "HEAD:refs/heads/feature")
        head = git(repo, "rev-parse", "HEAD")
    stage(repo, path)
    git(repo, "commit", "-q", "-m", "test: functional coverage for #383")
    commit = git(repo, "rev-parse", "HEAD")
    (tmp_path / "gate").mkdir()
    verdict = f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {head} -->"
    got = run_gate(tmp_path / "gate", ["src/a.py"], [verdict], made=(repo, head, commit))
    assert got["own_commit"] == ("true" if is_test else "false")
    done = push(repo, head)
    assert (done.returncode == 0) == is_test, done.stderr
    if not is_test:
        assert "nothing pushed: not a test file" in done.stderr
    assert (bare_git(bare, "rev-parse", "refs/heads/feature") != head) == is_test


def test_one_bad_path_last_in_the_list_blocks_the_whole_push(tmp_path):
    repo, bare, head = repo_at_tested_head(tmp_path)
    add_test(repo, "test_first.py")
    stage(repo, "zz/outside.py")
    done = push(repo, head)
    assert done.returncode == 1
    assert done.stderr.rstrip().endswith("unstage with git restore --staged: zz/outside.py")
    assert bare_git(bare, "rev-parse", "refs/heads/feature") == head
    assert git(repo, "rev-parse", "HEAD") == head
    staged = git(repo, "diff", "--cached", "--name-only").splitlines()
    assert staged == ["tests/test_first.py", "zz/outside.py"]


@pytest.mark.parametrize(
    "info",
    ["{}", "[]", '{"head": {}, "body": ""}', ""],
    ids=["no-head", "non-dict", "no-ref", "empty"],
)
def test_setup_step_survives_a_pr_payload_with_missing_keys(tmp_path, info):
    done, env_file = run_setup(tmp_path, f"cat <<'EOF'\n{info}\nEOF")
    assert done.returncode == 0, done.stderr
    assert env_file.read_text().splitlines()[-1] == "TESTER_ISSUE=97"
