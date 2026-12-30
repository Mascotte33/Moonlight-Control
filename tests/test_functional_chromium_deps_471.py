import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "chromium-deps.sh"
MISSING = "printf 'Missing system dependencies (1):\\n  fonts-x\\n'; exit 1"

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the script runs on Linux only")


class Machine:
    def __init__(self, path: Path):
        self.path = path
        self.lock = path / "lock"
        self.lock.touch()
        self.calls = path / "calls"
        self.calls.touch()
        self.tool("sudo", 'shift; exec "$@"')
        self.tool("dpkg", "exit 0")
        self.tool("dpkg-query", f"[ -e {path}/done ] && echo 'install ok installed'")

    def tool(self, name: str, body: str) -> None:
        (self.path / name).write_text(f"#!/bin/bash\n{body}\n")
        (self.path / name).chmod(0o755)

    def playwright(self, install: str, check: str = MISSING) -> None:
        self.tool(
            "playwright",
            f'if [[ "$*" == *--dry-run* ]]; then\n{check}\nfi\n'
            f"echo install >> {self.calls}\n{install}",
        )

    def start(self, limit: int = 30, budget: int = 390) -> subprocess.Popen:
        env = {
            **os.environ,
            "PATH": f"{self.path}:{os.environ['PATH']}",
            "PLAYWRIGHT": str(self.path / "playwright"),
            "CHROMIUM_DEPS_TIMEOUT": str(limit),
            "CHROMIUM_DEPS_BUDGET": str(budget),
            "CHROMIUM_DEPS_LOCK": str(self.lock),
        }
        return subprocess.Popen(  # noqa: S603 - fixed argv, repo script
            ["/bin/bash", str(SCRIPT)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def run(self, limit: int = 30, budget: int = 390) -> tuple[int, str, float]:
        started = time.monotonic()
        process = self.start(limit, budget)
        output, _ = process.communicate(timeout=80)
        return process.returncode, output, time.monotonic() - started

    def installs(self) -> int:
        return len(self.calls.read_text().split())


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


def wait_for(condition) -> None:
    deadline = time.monotonic() + 15
    while not condition():
        assert time.monotonic() < deadline, "the precondition was never reached"
        time.sleep(0.05)


def lock_is_free(path: Path) -> bool:
    with open(path) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


def test_a_killed_job_frees_the_lock_even_while_its_installer_still_runs(machine):
    pid_file = machine.path / "pid"
    machine.playwright(f"echo $$ > {pid_file}.new; mv {pid_file}.new {pid_file}; exec sleep 40")
    killed = machine.start()
    wait_for(pid_file.exists)
    installer = int(pid_file.read_text())
    try:
        assert not lock_is_free(machine.lock)
        killed.send_signal(signal.SIGKILL)
        killed.wait(timeout=5)
        os.kill(installer, 0)
        assert lock_is_free(machine.lock)
        machine.playwright(f"touch {machine.path}/done")
        code, output, _ = machine.run()
        assert code == 0, output
        assert "Chromium system packages are installed." in output
    finally:
        os.kill(installer, signal.SIGKILL)
        killed.stdout.close()


def test_apt_held_by_something_without_our_lock_is_retried_after_a_pause(machine):
    machine.playwright(
        f"[ $(wc -l < {machine.calls}) -ge 2 ] || "
        "{ echo 'E: Could not get lock /var/lib/dpkg/lock-frontend'; exit 100; }\n"
        f"touch {machine.path}/done"
    )
    code, output, took = machine.run(limit=4)
    assert code == 0, output
    assert "Install attempt 1 exited 100" in output
    assert took >= 4
    assert machine.installs() == 2


def test_an_installer_that_ignores_the_stop_signal_still_ends_inside_the_budget(machine):
    machine.playwright("trap '' TERM\nwhile :; do sleep 1; done")
    code, output, took = machine.run(limit=90, budget=50)
    assert code == 1
    assert took < 50
    assert "Install attempt 1 exited 137" in output
    assert "::error title=Chromium system packages::Still not installed after" in output
    assert output.rstrip().endswith("Missing: fonts-x")


def test_time_spent_waiting_for_the_lock_is_taken_from_the_install_time(machine):
    machine.playwright("sleep 60")
    with open(machine.lock) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        release = threading.Timer(8, fcntl.flock, (held, fcntl.LOCK_UN))
        release.start()
        code, output, took = machine.run(limit=90, budget=50)
        release.join()
    assert code == 1
    assert 8 <= took < 50
    assert machine.installs() >= 1
    assert "limit 90s" not in output
    assert output.rstrip().endswith("Missing: fonts-x")


def test_a_check_that_hangs_after_the_install_ends_inside_the_budget(machine):
    machine.playwright("exit 0", f"[ -s {machine.calls} ] && exec sleep 60\n{MISSING}")
    code, output, took = machine.run(limit=1, budget=45)
    assert code == 1
    assert took < 45
    assert "Missing: fonts-x" in output
    assert "Missing: unknown, the check exited 124" in output


def test_a_budget_with_no_room_to_install_names_the_packages_at_once(machine):
    machine.playwright("exit 0")
    code, output, took = machine.run(budget=25)
    assert code == 1
    assert took < 10
    assert "No time left to install them. Missing: fonts-x" in output
    assert machine.installs() == 0
