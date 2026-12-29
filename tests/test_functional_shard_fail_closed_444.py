import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("shard", ["0/2", "3/2", "1/0", "x/2", "2"])
def test_bad_shard_setting_never_passes_with_tests_left_out(shard):
    result = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-m", "pytest", "-q", "tests/test_ci_parallel_pytest.py"],
        cwd=ROOT,
        env={**os.environ, "MLC_TEST_SHARD": shard},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert " passed" not in result.stdout
