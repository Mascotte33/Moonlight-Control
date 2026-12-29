import shlex
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _ci_pytest_args():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    (run,) = [s["run"] for s in ci["jobs"]["python-tests"]["steps"] if "pytest" in s.get("run", "")]
    words = shlex.split(run)
    return words[words.index("pytest") + 1 :]


def test_ci_distribution_runs_every_test_and_reports_the_last_failure(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.parametrize('n', range(40))\n"
        "def test_ok(n):\n    pass\n\n\n"
        "@pytest.mark.skip(reason='sample')\n"
        "def test_skipped():\n    pass\n\n\n"
        "def test_last_fails():\n    assert False\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv from this repo's ci.yml
        [sys.executable, "-m", "pytest", *_ci_pytest_args()],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed, 40 passed, 1 skipped" in result.stdout
