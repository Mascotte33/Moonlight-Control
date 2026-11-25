import json
import subprocess

import pytest
from git_commit_repo import _git, make_commit
from test_functional_issue56 import GATE, _env

OWN = "test: functional coverage for #56"


def _run(tmp_path, repo, parent, head, author="github-actions[bot]"):
    bodies = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {parent} -->"] if parent else []
    api = {
        "pr": {"draft": False, "head": {"sha": head}, "labels": []},
        "pr_files": [{"filename": "src/a.py"}],
        "comments": [{"user": {"login": "claude[bot]"}, "body": b} for b in bodies],
        "commit": {"sha": head, "author": {"login": author}},
    }
    env = _env(tmp_path, api)
    proc = subprocess.run(  # noqa: S603 - fixed script path, stubbed gh
        ["bash", str(GATE), "57"],  # noqa: S607 - bash from PATH
        env=env,
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return dict(line.split("=", 1) for line in (tmp_path / "out").read_text().splitlines())


def test_baseline_tests_only_commit_is_own_head(tmp_path):
    repo, parent, head = make_commit(tmp_path, OWN, write=["tests/test_new.py"])
    assert _run(tmp_path, repo, parent, head)["own_head"] == "true"


def test_mode_change_on_application_code_is_not_tests_only(tmp_path):
    repo, parent, head = make_commit(tmp_path, "base2")
    (repo / "tests" / "test_new.py").write_text("x\n")
    _git(repo, "update-index", "--chmod=+x", "src/a.py")
    _git(repo, "add", "tests/test_new.py")
    _git(repo, "commit", "-q", "-m", OWN)
    parent, head = _git(repo, "rev-parse", "HEAD^"), _git(repo, "rev-parse", "HEAD")
    assert _run(tmp_path, repo, parent, head)["own_head"] == "false"


def test_directory_that_only_starts_with_tests_is_not_tests(tmp_path):
    repo, parent, head = make_commit(tmp_path, OWN, write=["tests_evil/x.py", "tests/test_new.py"])
    assert _run(tmp_path, repo, parent, head)["own_head"] == "false"


def test_root_commit_is_never_own_head(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_x.py").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", OWN)
    head = _git(repo, "rev-parse", "HEAD")
    assert _run(tmp_path, repo, "", head)["own_head"] == "false"


def test_own_subject_only_in_body_is_not_own_head(tmp_path):
    repo, parent, head = make_commit(
        tmp_path, f"chore: tweak\n\n{OWN}", write=["tests/test_new.py"]
    )
    assert _run(tmp_path, repo, parent, head)["own_head"] == "false"


def test_untrusted_author_with_tests_only_commit_is_not_own_head(tmp_path):
    repo, parent, head = make_commit(tmp_path, OWN, write=["tests/test_new.py"])
    assert _run(tmp_path, repo, parent, head, author="mallory")["own_head"] == "false"


def test_parent_without_verdict_is_not_own_head(tmp_path):
    repo, _, head = make_commit(tmp_path, OWN, write=["tests/test_new.py"])
    out = _run(tmp_path, repo, "", head)
    assert out["own_head"] == "false"


@pytest.mark.parametrize("name", ["tests/tést_ü.py", "tests/a\tb.py", 'tests/q"x.py'])
def test_unusual_test_file_names_do_not_crash_the_gate(tmp_path, name):
    repo, parent, head = make_commit(tmp_path, OWN, write=[name])
    out = _run(tmp_path, repo, parent, head)
    assert out["own_head"] in ("true", "false")
    assert json.dumps(out)


def test_symlink_in_tests_pointing_at_code_does_not_change_code(tmp_path):
    repo, parent, head = make_commit(tmp_path, "base2")
    (repo / "tests" / "link.py").symlink_to("../src/a.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", OWN)
    parent, head = _git(repo, "rev-parse", "HEAD^"), _git(repo, "rev-parse", "HEAD")
    assert _git(repo, "diff", "--name-only", parent, head) == "tests/link.py"
    assert _run(tmp_path, repo, parent, head)["own_head"] == "true"
