import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _pyproject():
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_ci_python_job_runs_the_whole_suite_in_parallel():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    runs = [s.get("run", "") for s in ci["jobs"]["python"]["steps"]]
    assert [r for r in runs if "pytest" in r] == [
        "uv run pytest -q -n auto --dist worksteal --durations=25"
    ]


def test_xdist_is_a_dev_dependency():
    dev = _pyproject()["dependency-groups"]["dev"]
    assert any(d.startswith("pytest-xdist") for d in dev)


def test_plain_pytest_stays_serial():
    assert "addopts" not in _pyproject()["tool"]["pytest"]["ini_options"]


def test_every_ci_job_that_runs_the_suite_installs_chromium_first():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    for name, job in ci["jobs"].items():
        runs = [s.get("run", "") for s in job["steps"]]
        suite = [i for i, r in enumerate(runs) if r.startswith("uv run pytest")]
        if not suite:
            continue
        install = [i for i, r in enumerate(runs) if "playwright install chromium" in r]
        assert install and install[0] < suite[0], f"{name} runs tests/e2e without chromium"
