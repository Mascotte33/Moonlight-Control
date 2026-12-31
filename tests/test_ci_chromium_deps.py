import fcntl
import os
import re
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "chromium-deps.sh"
STEP = "bash scripts/ci/chromium-deps.sh"
INSTALLED = "echo 'All system dependencies are installed.'"
MISSING = "printf 'Missing system dependencies (1):\\n  fonts-x\\n'; exit 1"


class Runner:
    def __init__(self, path: Path):
        self.path = path
        self.calls = path / "calls"
        self.calls.touch()

    def tool(self, name: str, body: str) -> None:
        tool = self.path / name
        tool.write_text(f"#!/bin/bash\n{body}\n")
        tool.chmod(0o755)

    def run(
        self,
        check: str,
        install: str = "exit 0",
        sudo: str = 'shift; exec "$@"',
        limit: str = "1",
        keep_dpkg_query: bool = False,
        budget: str = "390",
        lock: Path | None = None,
    ):
        self.prepare(check, install, sudo, keep_dpkg_query)
        return self.start(limit, budget, lock)

    def prepare(self, check: str, install: str, sudo: str, keep_dpkg_query: bool) -> None:
        self.tool(
            "playwright",
            f'if [[ "$*" == *--dry-run* ]]; then\n{check}\nelse\n'
            f"echo install >> {self.calls}\n{install}\nfi",
        )
        self.tool("sudo", sudo)
        self.tool("dpkg", "exit 0")
        if not keep_dpkg_query:
            self.tool("dpkg-query", f"[ -e {self.path}/done ] && echo 'install ok installed'")

    def start(self, limit: str, budget: str, lock: Path | None = None):
        env = {
            **os.environ,
            "PATH": f"{self.path}:{os.environ['PATH']}",
            "PLAYWRIGHT": str(self.path / "playwright"),
            "CHROMIUM_DEPS_TIMEOUT": limit,
            "CHROMIUM_DEPS_BUDGET": budget,
            "CHROMIUM_DEPS_LOCK": str(lock or self.path),
        }
        return subprocess.run(  # noqa: S603 - fixed argv, repo script
            ["/bin/bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=90
        )

    def installs(self) -> int:
        return len(self.calls.read_text().split())

    def check(self) -> str:
        return f"if [ -e {self.path}/done ]; then {INSTALLED}; else {MISSING}; fi"


@pytest.fixture
def runner(tmp_path):
    return Runner(tmp_path)


def test_installed_packages_are_not_installed_again(runner):
    result = runner.run(INSTALLED)
    assert result.returncode == 0, result.stdout
    assert runner.installs() == 0


def test_pending_upgrades_of_installed_packages_do_not_count_as_missing(runner):
    (runner.path / "done").touch()
    result = runner.run(MISSING, sudo="exit 1")
    assert result.returncode == 0, result.stdout
    assert runner.installs() == 0


def test_missing_packages_are_installed(runner):
    result = runner.run(runner.check(), f"touch {runner.path}/done")
    assert result.returncode == 0, result.stdout
    assert runner.installs() == 1


def test_a_stalled_download_is_cut_off_and_retried(runner):
    second = f"if [ -e {runner.path}/once ]; then touch {runner.path}/done; "
    stall = f"else touch {runner.path}/once; sleep 30; fi"
    result = runner.run(runner.check(), second + stall)
    assert result.returncode == 0, result.stdout
    assert "Install attempt 1 exited 124" in result.stdout
    assert runner.installs() == 2


@pytest.mark.parametrize("install", ["sleep 30", "exit 100", "exit 0"])
def test_packages_still_missing_fail_the_step_and_are_named(runner, install):
    result = runner.run(runner.check(), install)
    assert result.returncode == 1
    assert "::error title=Chromium system packages::" in result.stdout
    assert "Missing: fonts-x" in result.stdout
    assert runner.installs() == 3


def test_missing_packages_without_sudo_fail_the_step(runner):
    result = runner.run(runner.check(), sudo="exit 1")
    assert result.returncode == 1
    assert "passwordless sudo" in result.stdout
    assert runner.installs() == 0


@pytest.mark.parametrize("check", ["echo 'E: no package lists' >&2; exit 1", "exit 0"])
def test_a_check_that_cannot_tell_never_passes(runner, check):
    result = runner.run(check)
    assert result.returncode == 1
    assert "Missing: unknown" in result.stdout
    assert runner.installs() == 3


def test_one_missing_package_at_the_end_of_the_list_is_found(runner):
    runner.tool("dpkg-query", '[ "${@: -1}" = fonts-a ] && echo "install ok installed"')
    listing = "printf 'Missing system dependencies (2):\\n  fonts-a\\n  fonts-z\\n'; exit 1"
    result = runner.run(listing, sudo="exit 1", keep_dpkg_query=True)
    assert result.returncode == 1
    assert "Missing: fonts-z" in result.stdout


@pytest.mark.parametrize("limit", ["0", "-1", "nan", "inf", "1.5"])
def test_a_limit_that_would_not_limit_is_refused_before_anything_runs(runner, limit):
    result = runner.run(runner.check(), limit=limit)
    assert result.returncode == 1
    assert "positive whole number" in result.stdout
    assert runner.installs() == 0


@pytest.mark.parametrize("budget", ["0", "-1", "nan", "inf", "1.5"])
def test_a_budget_that_would_not_limit_is_refused_before_anything_runs(runner, budget):
    result = runner.run(runner.check(), budget=budget)
    assert result.returncode == 1
    assert "CHROMIUM_DEPS_BUDGET must be a positive whole number" in result.stdout
    assert runner.installs() == 0


def test_jobs_that_need_packages_together_share_one_install(runner):
    apt = (
        f"mkdir {runner.path}/apt || exit 100\n"
        f"sleep 4; touch {runner.path}/done; rmdir {runner.path}/apt"
    )
    runner.prepare(runner.check(), apt, 'shift; exec "$@"', False)
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda _: runner.start("30", "390"), range(3)))
    assert [r.returncode for r in results] == [0, 0, 0], [r.stdout for r in results]
    assert runner.installs() == 1
    assert sum("installed by another job" in r.stdout for r in results) == 2


def test_a_waiting_job_installs_itself_when_the_other_job_did_not(runner):
    with open(runner.calls) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        release = threading.Timer(2, fcntl.flock, (held, fcntl.LOCK_UN))
        release.start()
        started = time.monotonic()
        result = runner.run(runner.check(), f"touch {runner.path}/done", lock=runner.calls)
        waited = time.monotonic() - started
        release.join()
    assert result.returncode == 0, result.stdout
    assert waited >= 1.5
    assert runner.installs() == 1


def test_a_lock_that_is_never_released_fails_in_time_and_names_the_packages(runner):
    with open(runner.calls) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        started = time.monotonic()
        result = runner.run(runner.check(), budget="35", lock=runner.calls)
        assert time.monotonic() - started < 35
    assert result.returncode == 1
    assert "Another job still held the install lock" in result.stdout
    assert "Missing: fonts-x" in result.stdout
    assert runner.installs() == 0


def test_a_lock_that_cannot_be_opened_fails_the_step(runner):
    result = runner.run(runner.check(), lock=runner.path / "absent")
    assert result.returncode == 1
    assert "Cannot open the install lock" in result.stdout
    assert "Missing: fonts-x" in result.stdout
    assert runner.installs() == 0


def test_slow_checks_and_installs_end_inside_the_budget_with_the_names(runner):
    started = time.monotonic()
    result = runner.run(f"sleep 1; {MISSING}", "sleep 50", limit="90", budget="50")
    assert time.monotonic() - started < 50
    assert result.returncode == 1
    assert "Missing: fonts-x" in result.stdout
    assert 1 <= runner.installs() < 3


def test_a_hung_check_is_cut_off_inside_the_budget(runner):
    started = time.monotonic()
    result = runner.run("sleep 50", budget="30")
    assert time.monotonic() - started < 30
    assert result.returncode == 1
    assert "Missing: unknown, the check exited 124" in result.stdout
    assert runner.installs() == 0


def test_a_slow_first_check_gets_a_longer_second_try_before_sudo_is_needed(runner):
    checks = runner.path / "checks"
    slow = f"echo check >> {checks}; [ $(wc -l < {checks}) -ge 2 ] || exec sleep 50; sleep 22"
    result = runner.run(f"{slow}; {INSTALLED}", sudo="exit 1")
    assert result.returncode == 0, result.stdout
    assert "already installed" in result.stdout
    assert len(checks.read_text().split()) == 2
    assert runner.installs() == 0


def test_a_first_check_that_always_hangs_is_retried_once_inside_the_budget(runner):
    checks = runner.path / "checks"
    started = time.monotonic()
    result = runner.run(f"echo check >> {checks}; exec sleep 50", budget="60")
    assert time.monotonic() - started < 60
    assert result.returncode == 1
    assert "No time left to install them. Missing: unknown, the check exited 124" in result.stdout
    assert len(checks.read_text().split()) == 2
    assert runner.installs() == 0


def test_a_first_check_that_fails_without_a_timeout_is_not_retried(runner):
    checks = runner.path / "checks"
    result = runner.run(f"echo check >> {checks}; exit 1", sudo="exit 1")
    assert result.returncode == 1
    assert "passwordless sudo" in result.stdout
    assert len(checks.read_text().split()) == 1


def test_the_default_lock_is_readable_by_every_runner_user():
    [lock] = re.findall(r"CHROMIUM_DEPS_LOCK:-([^}]+)}", SCRIPT.read_text())
    assert lock == "/var/lib/dpkg"
    if Path(lock).exists():
        assert Path(lock).stat().st_mode & stat.S_IROTH


@pytest.mark.parametrize("job", ["python-tests", "ansible"])
def test_both_ci_jobs_bound_the_package_step_before_the_tests(job):
    spec = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"][job]
    runs = [step.get("run", "") for step in spec["steps"]]
    [index] = [i for i, run in enumerate(runs) if run == STEP]
    step = spec["steps"][index]
    assert 0 < step["timeout-minutes"] < spec["timeout-minutes"] == 15
    [budget] = re.findall(r"CHROMIUM_DEPS_BUDGET:-(\d+)}", SCRIPT.read_text())
    assert int(budget) + 15 <= step["timeout-minutes"] * 60
    assert not step.get("continue-on-error")
    assert step.get("working-directory", ".") == "."
    assert index < next(i for i, run in enumerate(runs) if run.startswith("uv run pytest"))
    assert not any("install-deps" in run for run in runs)
