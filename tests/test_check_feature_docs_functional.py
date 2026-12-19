import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "check-feature-docs.py"
spec = importlib.util.spec_from_file_location("check_feature_docs_ft", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_unknown_base_fails_closed(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)  # noqa: S607 git from PATH
    result = subprocess.run(  # noqa: S603 fixed argv, no shell
        [sys.executable, str(SCRIPT), "--base", "deadbeef"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0


def test_last_offender_listed_among_many():
    files = ["tests/a.py", "docs/x.md", "src/mlc/agent/a.py", "src/mlc/bot/b.py"]
    assert module.check(files, ["other", "x"]) == ["src/mlc/agent/a.py", "src/mlc/bot/b.py"]


@pytest.mark.parametrize("labels", ["no-feature-change", " a , no-feature-change ,"])
def test_label_parsing_in_main(labels, monkeypatch):
    monkeypatch.setattr(module, "changed_files", lambda base: ["src/mlc/a.py"])
    assert module.main(["--base", "x", "--labels", labels]) == 0


def test_similar_label_does_not_skip(monkeypatch):
    monkeypatch.setattr(module, "changed_files", lambda base: ["src/mlc/a.py"])
    assert module.main(["--base", "x", "--labels", "no-feature-change-ish"]) == 1


def test_nested_ansible_yml_not_user_facing():
    assert not module.is_user_facing("infra/ansible/inventory/hosts.yml")
