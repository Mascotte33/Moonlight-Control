from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def runs(job):
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    return [step.get("run", "") for step in jobs[job]["steps"]]


def test_ansible_tests_and_converge_run_in_separate_jobs():
    converge = 'bash scripts/ci/ansible-converge.sh "$RUNNER_TEMP/ansible-converge"'
    assert "uv run ansible-lint" in runs("ansible")
    assert "uv run pytest -q tests" in runs("ansible")
    assert converge not in runs("ansible")
    assert converge in runs("ansible-converge")


def test_both_jobs_watch_the_same_paths():
    [tests] = [run for run in runs("ansible") if "git diff --quiet" in run]
    [converge] = [run for run in runs("ansible-converge") if "git diff --quiet" in run]
    assert tests == converge
