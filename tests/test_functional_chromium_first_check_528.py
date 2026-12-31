import re
import time

import pytest
from test_ci_chromium_deps import INSTALLED, MISSING, SCRIPT, Runner

RETRY = "The first check was cut off, checking once more for up to {}s"


@pytest.fixture
def runner(tmp_path):
    return Runner(tmp_path)


def first_hangs(runner, later):
    checks = runner.path / "checks"
    return f"echo check >> {checks}; [ $(wc -l < {checks}) -ge 2 ] || exec sleep 50; {later}"


def checks(runner):
    return len((runner.path / "checks").read_text().split())


def test_a_retry_that_finds_missing_packages_still_installs_them(runner):
    result = runner.run(first_hangs(runner, runner.check()), f"touch {runner.path}/done")
    assert result.returncode == 0, result.stdout
    assert RETRY.format(60) in result.stdout
    assert "Missing: fonts-x" in result.stdout
    assert "Chromium system packages are installed." in result.stdout
    assert runner.installs() == 1
    assert checks(runner) == 4


def test_a_retry_that_finds_missing_packages_names_them_without_sudo(runner):
    result = runner.run(first_hangs(runner, MISSING), sudo="exit 1")
    assert result.returncode == 1
    assert "without passwordless sudo. Missing: fonts-x" in result.stdout
    assert "unknown" not in result.stdout
    assert checks(runner) == 2


def test_no_retry_starts_when_the_budget_has_no_room_for_it(runner):
    started = time.monotonic()
    result = runner.run(first_hangs(runner, INSTALLED), budget="40")
    assert time.monotonic() - started < 40
    assert result.returncode == 1
    assert "No time left to install them. Missing: unknown, the check exited 124" in result.stdout
    assert "checking once more" not in result.stdout
    assert checks(runner) == 1


def test_a_retry_that_ignores_the_stop_signal_still_ends_inside_the_budget(runner):
    stubborn = "trap '' TERM; while :; do sleep 1; done"
    started = time.monotonic()
    result = runner.run(first_hangs(runner, stubborn), budget="60")
    assert time.monotonic() - started < 60
    assert result.returncode == 1
    [granted] = re.findall(RETRY.format(r"(\d+)"), result.stdout)
    assert 0 < int(granted) <= 15
    assert "No time left to install them. Missing: unknown, the check exited 137" in result.stdout
    assert checks(runner) == 2
    assert runner.installs() == 0


def test_the_loop_names_say_what_they_hold():
    script = SCRIPT.read_text()
    assert "for pair in limit:CHROMIUM_DEPS_TIMEOUT budget:CHROMIUM_DEPS_BUDGET; do" in script
    assert "var=${pair%%:*}" in script
    assert not re.search(r"\bvalue\b", script)
