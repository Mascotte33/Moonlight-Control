import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "check-feature-docs.py"
spec = importlib.util.spec_from_file_location("check_feature_docs", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

ROLE = "infra/ansible/roles/firmware_flash/tasks/main.yml"


def test_role_without_feature_fails():
    assert module.check([ROLE], []) == [ROLE]


def test_role_with_feature_passes():
    assert module.check([ROLE, "verify/features/deploy.md"], []) == []


def test_tests_only_diff_passes():
    assert module.check(["tests/test_x.py", "docs/lessons.md", "scripts/ci/x.py"], []) == []


def test_label_skips():
    assert module.check([ROLE], ["no-feature-change"]) == []


@pytest.mark.parametrize(
    "path",
    [
        "src/mlc/agent/app.py",
        "infra/ansible/deploy.yml",
        "verify/scripts/mlc-verify",
        ROLE,
        "contract/state.v1.json",
        "infra/ansible/group_vars/laptops/main.yml",
        ".github/workflows/nightly-hil.yml",
        "scripts/ci/phase-report.py",
        "scripts/ci/phase-close.py",
    ],
)
def test_user_facing_paths(path):
    assert module.is_user_facing(path)


@pytest.mark.parametrize(
    "path",
    [
        "infra/ansible/inventory/all.yml",
        "infra/ansible/tests/x.py",
        "tests/a.py",
        "verify/features/a.md",
    ],
)
def test_other_paths_not_user_facing(path):
    assert not module.is_user_facing(path)


def git(cwd, *args):
    subprocess.run(  # noqa: S603 fixed argv, no shell
        ["git", *args],  # noqa: S607 git from PATH
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_cli_exit_codes(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "a@b.c")
    git(tmp_path, "config", "user.name", "a")
    (tmp_path / "README").write_text("x")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    git(tmp_path, "checkout", "-qb", "pr")
    (tmp_path / "src/mlc").mkdir(parents=True)
    (tmp_path / "src/mlc/a.py").write_text("x")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "change")

    def run(*extra):
        return subprocess.run(  # noqa: S603 fixed argv, no shell
            [sys.executable, str(SCRIPT), "--base", "main", *extra],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )

    assert run().returncode == 1
    assert run("--labels", "no-feature-change").returncode == 0
    (tmp_path / "verify/features").mkdir(parents=True)
    (tmp_path / "verify/features/a.md").write_text("x")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "docs")
    assert run().returncode == 0


def test_feature_docs_workflow_reruns_on_label_change():
    text = (SCRIPT.parents[2] / ".github/workflows/feature-docs.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    triggers = workflow.get("on", workflow.get(True))["pull_request"]["types"]
    assert {"labeled", "unlabeled"} <= set(triggers)
