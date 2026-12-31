import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ["tests/test_ci_draft_skip.py", "tests/test_ci_parallel_pytest.py", "tests/e2e"]


def _jobs():
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]


def _collect(shard):
    env = {k: v for k, v in os.environ.items() if k != "MLC_TEST_SHARD"}
    if shard:
        env["MLC_TEST_SHARD"] = shard
    result = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *SAMPLE],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if "::" in line]


def test_ci_shards_together_run_every_test_once():
    job = _jobs()["python-tests"]
    shards = job["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1))
    assert job["env"]["MLC_TEST_SHARD"] == f"${{{{ matrix.shard }}}}/{len(shards)}"
    parts = [_collect(f"{s}/{len(shards)}") for s in shards]
    assert all(parts)
    assert sorted(sum(parts, [])) == sorted(_collect(None))


def test_a_slow_runner_has_room_to_finish_its_shard():
    job = _jobs()["python-tests"]
    assert len(job["strategy"]["matrix"]["shard"]) >= 3
    assert job["timeout-minutes"] >= 15


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", "skipped", ""])
def test_required_python_check_passes_only_when_every_shard_succeeded(result):
    gate = _jobs()["python"]
    assert gate["needs"] == "python-tests"
    (step,) = gate["steps"]
    assert step["env"] == {"RESULT": "${{ needs.python-tests.result }}"}
    env = {**os.environ, "RESULT": result}
    code = subprocess.run(["bash", "-c", step["run"]], env=env).returncode  # noqa: S603, S607 - step from this repo's ci.yml
    assert (code == 0) == (result == "success")
