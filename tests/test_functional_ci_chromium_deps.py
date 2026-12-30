import os
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "chromium-deps.sh"
PLAYWRIGHT = Path(sysconfig.get_path("scripts")) / "playwright"

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the script runs on Linux only")


def tool(path: Path, name: str, body: str) -> None:
    (path / name).write_text(f"#!/bin/bash\n{body}\n")
    (path / name).chmod(0o755)


def run_script(path: Path, playwright: Path, limit: str = "1"):
    env = {
        **os.environ,
        "PATH": f"{path}:{os.environ['PATH']}",
        "PLAYWRIGHT": str(playwright),
        "CHROMIUM_DEPS_TIMEOUT": limit,
        "CHROMIUM_DEPS_LOCK": str(path),
    }
    return subprocess.run(  # noqa: S603 - fixed argv, repo script
        ["/bin/bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=90
    )


def real_playwright_with_fake_apt(path: Path, installed: str) -> subprocess.CompletedProcess:
    tool(
        path,
        "apt-get",
        "echo 'Inst fonts-old [1.0] (1.1 Ubuntu:24.04 [all])'\n"
        "echo 'Inst fonts-new (1.0 Ubuntu:24.04 [all])'\n"
        "echo 'Conf fonts-new (1.0 Ubuntu:24.04 [all])'",
    )
    tool(
        path, "dpkg-query", f'case "${{@: -1}}" in {installed}) echo "install ok installed";; esac'
    )
    tool(path, "sudo", "exit 1")
    return run_script(path, PLAYWRIGHT)


def test_the_real_playwright_listing_is_read_and_only_absent_packages_are_named(tmp_path):
    result = real_playwright_with_fake_apt(tmp_path, "fonts-old")
    assert result.returncode == 1, result.stdout
    assert "Missing: fonts-new \n" in result.stdout
    assert "fonts-old" not in result.stdout


def test_the_real_playwright_listing_of_upgrades_alone_passes(tmp_path):
    result = real_playwright_with_fake_apt(tmp_path, "fonts-old|fonts-new")
    assert result.returncode == 0, result.stdout


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_the_time_limit_also_kills_the_processes_the_installer_started(tmp_path):
    pids = tmp_path / "pids"
    tool(
        tmp_path,
        "playwright",
        'if [[ "$*" == *--dry-run* ]]; then\n'
        "printf 'Missing system dependencies (1):\\n  fonts-x\\n'; exit 1\n"
        f"else\nbash -c 'sleep 60 & echo $! >> {pids}; wait'\nfi",
    )
    tool(tmp_path, "sudo", 'shift; exec "$@"')
    tool(tmp_path, "dpkg", "exit 0")
    tool(tmp_path, "dpkg-query", "exit 1")

    result = run_script(tmp_path, tmp_path / "playwright")

    assert result.returncode == 1, result.stdout
    started = [int(pid) for pid in pids.read_text().split()]
    assert len(started) == 3
    deadline = time.monotonic() + 5
    while any(map(alive, started)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(map(alive, started))


@pytest.mark.parametrize("job", ["python-tests", "ansible"])
def test_no_later_step_runs_after_the_package_step_fails(job):
    spec = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"][job]
    steps = spec["steps"]
    [index] = [i for i, s in enumerate(steps) if "chromium-deps.sh" in s.get("run", "")]
    assert not spec.get("continue-on-error")
    for step in steps[index + 1 :]:
        condition = str(step.get("if", ""))
        assert not any(word in condition for word in ("always(", "failure(", "cancelled("))
