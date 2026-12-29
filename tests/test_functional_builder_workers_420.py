import os
import subprocess
import sys

import pytest
from test_moonlight_builder_launch import FAKE_GIT, ROOT, pwsh, render

pytestmark = pytest.mark.skipif(pwsh is None, reason="pwsh not installed")

VAR = "PYTEST_XDIST_AUTO_NUM_WORKERS"
FAKE_CLAUDE = f"""#!/bin/bash
cd "$SUITE" && bash -c '"{sys.executable}" -m pytest -n auto -p no:cacheprovider' > "$OUT" 2>&1
"""


def workers_started(tmp_path, cmd, inherited):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {"git": FAKE_GIT, "claude": FAKE_CLAUDE}.items():
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "pytest.ini").write_text("[pytest]\n")
    (suite / "test_one.py").write_text("def test_one():\n    pass\n")
    env = {k: v for k, v in os.environ.items() if k not in (VAR, "PYTEST_ADDOPTS")}
    env |= inherited | {
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "HOME": str(home),
        "LOG": str(tmp_path / "git.txt"),
        "ROOT_DIR": str(tmp_path),
        "REPO_ROOT": str(ROOT),
        "SUITE": str(suite),
        "OUT": str(tmp_path / "pytest.txt"),
    }
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env=env,
        timeout=60,
    )
    output = (tmp_path / "pytest.txt").read_text()
    assert result.returncode == 0, output
    return output


@pytest.mark.parametrize("inherited", [{}, {VAR: "16"}], ids=["unset", "already-16"])
@pytest.mark.parametrize(("round_", "repo"), [(0, ""), (3, "Mascotte33/Moonlight")])
def test_real_xdist_started_by_a_builder_runs_5_workers(tmp_path, round_, repo, inherited):
    cmd = render(tmp_path, 7, round_, repo)
    assert "created: 5/5 workers" in workers_started(tmp_path, cmd, inherited)


def test_ci_does_not_cap_its_test_workers():
    for workflow in (ROOT / ".github").rglob("*.yml"):
        assert VAR not in workflow.read_text(), workflow
