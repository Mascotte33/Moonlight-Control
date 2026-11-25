import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parent / "test_pr_gate_functional.py"


@pytest.mark.parametrize("tool", ["jq", "git", "bash"])
def test_missing_tool_fails_with_clear_message(tmp_path, tool):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("jq", "git", "bash"):
        if name != tool:
            real = shutil.which(name)
            (bindir / name).symlink_to(real)
    env = {"PATH": str(bindir), "HOME": str(tmp_path)}
    code = "import sys,pytest;sys.exit(pytest.main(['-q','-p','no:cacheprovider',sys.argv[1]]))"
    result = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-I", "-c", code, str(TESTS)],
        env=env,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    out = result.stdout + result.stderr
    assert result.returncode != 0
    assert f"pr-gate.sh needs {tool} on PATH" in out
    assert "passed" not in out.split("\n")[-2]
