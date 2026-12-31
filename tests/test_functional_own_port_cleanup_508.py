import os
import signal
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import own_port
import pytest
from test_panel_refresh_functional import SHELL, panel, refresh_limit  # noqa: F401 - fixtures

TESTS = Path(__file__).parent
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
PANEL_FILES = [
    "test_panel_refresh_functional.py",
    "test_panel_refresh_limit_functional.py",
    "test_panel_refresh_failures_functional.py",
]


def launcher(stack, started, argv=None, before=None):
    def launch(port):
        if before:
            before(port)
        proc = subprocess.Popen(argv or SLEEPER)  # noqa: S603 - fixed argv
        stack.callback(proc.wait, 5)
        stack.callback(proc.kill)
        started.append(proc)
        return proc

    return launch


def test_the_missing_proc_table_of_windows_stops_the_started_server(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(own_port, "TABLES", (str(tmp_path / "no-proc"),))
    with ExitStack() as stack:
        with pytest.raises(FileNotFoundError, match="no-proc"):
            own_port.start_on_own_port(launcher(stack, started), tmp_path / "server.log")
        assert [proc.returncode is not None for proc in started] == [True]


def test_a_real_interrupt_during_the_check_stops_the_started_server(tmp_path, monkeypatch):
    started = []

    def interrupt(pid, port):
        signal.raise_signal(signal.SIGINT)
        return False

    monkeypatch.setattr(own_port, "listens", interrupt)
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with ExitStack() as stack:
            with pytest.raises(KeyboardInterrupt):
                own_port.start_on_own_port(launcher(stack, started), tmp_path / "server.log")
            assert [proc.returncode is not None for proc in started] == [True]
    finally:
        signal.signal(signal.SIGINT, previous)


@pytest.mark.parametrize("outcome", [pytest.fail, pytest.skip])
def test_a_pytest_outcome_in_the_check_stops_the_started_server(tmp_path, monkeypatch, outcome):
    started = []
    monkeypatch.setattr(own_port, "listens", lambda pid, port: outcome("from the check"))
    with ExitStack() as stack:
        with pytest.raises(outcome.Exception, match="from the check"):
            own_port.start_on_own_port(launcher(stack, started), tmp_path / "server.log")
        assert [proc.returncode is not None for proc in started] == [True]


def test_every_retried_server_is_stopped_before_the_next_one_starts(tmp_path, monkeypatch):
    log = tmp_path / "server.log"
    started = []
    alive_at_launch = []

    def taken(pid, port):
        log.write_text("address already in use")
        raise OSError("check failed")

    def record(port):
        alive_at_launch.append([proc for proc in started if proc.returncode is None])

    monkeypatch.setattr(own_port, "listens", taken)
    with ExitStack() as stack:
        with pytest.raises(AssertionError, match="no own port"):
            own_port.start_on_own_port(launcher(stack, started, before=record), log)
        assert alive_at_launch == [[]] * own_port.ATTEMPTS
        assert [proc.returncode is not None for proc in started] == [True] * own_port.ATTEMPTS


@pytest.mark.skipif(SHELL is None, reason="PowerShell is not installed")
def test_a_failing_check_leaves_no_real_panel_server(request, tmp_path, monkeypatch):
    seen = []

    def fail(pid, port):
        deadline = time.monotonic() + 5
        while not (command := Path(f"/proc/{pid}/cmdline").read_bytes()):
            assert time.monotonic() < deadline, "the started server has no command line"
            time.sleep(0.01)
        assert b"serve-panel.ps1" in command
        seen.append(pid)
        raise FileNotFoundError("/proc/net/tcp")

    monkeypatch.setattr(own_port, "listens", fail)
    with pytest.raises(FileNotFoundError, match="/proc/net/tcp"):
        request.getfixturevalue("panel")
    assert len(seen) == 1
    assert not Path(f"/proc/{seen[0]}").exists()


@pytest.mark.skipif(SHELL is None, reason="PowerShell is not installed")
def test_without_owner_proof_the_panel_files_skip_and_start_no_server(tmp_path):
    started = tmp_path / "started.txt"
    (tmp_path / "no_owner_proof.py").write_text(
        "import subprocess\n"
        "import own_port\n"
        f"own_port.TABLES = ({str(tmp_path / 'no-proc')!r},)\n"
        "real = subprocess.Popen.__init__\n"
        "def record(self, argv, *args, **options):\n"
        "    if 'serve-panel.ps1' in ' '.join(map(str, argv)):\n"
        f"        open({str(started)!r}, 'a').write(' '.join(map(str, argv)) + '\\n')\n"
        "    real(self, argv, *args, **options)\n"
        "subprocess.Popen.__init__ = record\n"
    )
    inherited = {k: v for k, v in os.environ.items() if k != "MLC_TEST_SHARD"}
    run = subprocess.run(  # noqa: S603 - fixed argv, repo tests
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no_owner_proof"]
        + ["-p", "no:cacheprovider"]
        + [str(TESTS / name) for name in PANEL_FILES],
        cwd=TESTS.parent,
        env={**inherited, "PYTHONPATH": os.pathsep.join([str(tmp_path), str(TESTS)])},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "6 passed, 9 skipped" in run.stdout
    assert "cannot prove who owns the port" in run.stdout
    servers = started.read_text().splitlines()
    assert len(servers) == 6
    assert all("-RefreshLimitSeconds" in line for line in servers)
    limits = sorted(line.rsplit(" ", 1)[1] for line in servers)
    assert limits == sorted(["nan", "inf", "0", "-1", "0.4", "86401"])
