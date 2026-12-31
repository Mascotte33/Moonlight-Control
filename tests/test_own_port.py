import re
import secrets
import signal
import socket
import subprocess
import sys
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import own_port
import pytest
import test_functional_own_port_cleanup_508 as cleanup
from hub_fake_agent import fake_agent
from hub_push_kit import start_hub
from test_agent_end_to_end import start_agent
from test_panel_refresh_functional import panel, refresh_limit  # noqa: F401 - fixtures

from mlc.observability.fake_push import FakePush
from mlc.observability.hub_process import HubProcess
from mlc.observability.waiting import wait_until

TESTS = Path(__file__).parent


def hand_out(monkeypatch, *first):
    ports = iter(first)
    real = own_port.free_port
    monkeypatch.setattr(own_port, "free_port", lambda: next(ports, None) or real())


def test_agent_starts_on_a_new_port_when_the_chosen_one_is_taken(ipc_root, monkeypatch):
    token = secrets.token_hex(32)
    with fake_agent() as (url, seen), ExitStack() as stack:
        taken = int(url.rpartition(":")[2])
        hand_out(monkeypatch, taken)
        proc, port = start_agent(stack, ipc_root, token)
        assert port != taken
        assert own_port.listens(proc.pid, port)
        reply = httpx.get(
            f"http://127.0.0.1:{port}/openapi.json",
            headers={"Authorization": f"Bearer {token}"},
            trust_env=False,
        )
        assert reply.status_code == 200
        assert seen == []
        rows = Path("/proc/net/tcp").read_text().splitlines()[1:]
        bound = {r.split()[1] for r in rows if r.split()[1].endswith(f":{port:04X}")}
        assert {address.partition(":")[0] for address in bound} == {"0100007F"}


def test_a_stranger_on_the_port_is_never_taken_for_the_server(tmp_path, monkeypatch):
    log = tmp_path / "server.log"
    started = []
    with socket.create_server(("127.0.0.1", 0)) as stranger, ExitStack() as stack:
        taken = stranger.getsockname()[1]
        hand_out(monkeypatch, taken)

        def launch(port):
            started.append(port)
            code = (
                "import socket,sys,time\n"
                "time.sleep(0.5)\n"
                "server = socket.create_server(('127.0.0.1', int(sys.argv[1])))\n"
                "time.sleep(60)\n"
            )
            with log.open("w") as sink:
                proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                    [sys.executable, "-c", code, str(port)], stderr=sink
                )
            stack.callback(proc.wait, 5)
            stack.callback(proc.kill)
            return proc

        _, port = own_port.start_on_own_port(launch, log)
    assert started == [taken, port]
    assert port != taken


@pytest.mark.parametrize(
    "code", ["raise SystemExit('boom: permission denied')", "raise SystemExit(0)"]
)
def test_any_other_start_failure_fails_at_once(tmp_path, code):
    log = tmp_path / "server.log"
    started = []

    def launch(port):
        started.append(port)
        with log.open("w") as sink:
            return subprocess.Popen([sys.executable, "-c", code], stderr=sink)  # noqa: S603 - fixed argv

    with pytest.raises(AssertionError, match="server exited"):
        own_port.start_on_own_port(launch, log)
    assert len(started) == 1


def test_an_error_raised_by_the_launcher_is_not_retried(tmp_path):
    started = []

    def launch(port):
        started.append(port)
        raise RuntimeError("no such binary")

    with pytest.raises(RuntimeError, match="no such binary"):
        own_port.start_on_own_port(launch, tmp_path / "server.log")
    assert len(started) == 1


@pytest.mark.parametrize("error", [RuntimeError, FileNotFoundError, KeyboardInterrupt])
def test_a_failing_ownership_check_stops_the_started_server(tmp_path, monkeypatch, error):
    started = []

    def fail(pid, port):
        raise error("check failed")

    monkeypatch.setattr(own_port, "listens", fail)
    with ExitStack() as stack:

        def launch(port):
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # noqa: S603 - fixed argv
            stack.callback(proc.wait, 5)
            stack.callback(proc.kill)
            started.append(proc)
            return proc

        with pytest.raises(error, match="check failed"):
            own_port.start_on_own_port(launch, tmp_path / "server.log")
        assert len(started) == 1
        assert started[0].returncode is not None


def test_a_server_that_never_listens_is_stopped(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(own_port, "START_S", 0.2)
    monkeypatch.setattr(own_port, "listens", lambda pid, port: False)
    with ExitStack() as stack:

        def launch(port):
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # noqa: S603 - fixed argv
            stack.callback(proc.wait, 5)
            stack.callback(proc.kill)
            started.append(proc)
            return proc

        with pytest.raises(AssertionError, match="never listened"):
            own_port.start_on_own_port(launch, tmp_path / "server.log")
        assert started[0].returncode is not None


@pytest.mark.parametrize(
    "case, extra",
    [
        (cleanup.test_the_missing_proc_table_of_windows_stops_the_started_server, ()),
        (cleanup.test_a_real_interrupt_during_the_check_stops_the_started_server, ()),
        (cleanup.test_a_pytest_outcome_in_the_check_stops_the_started_server, (pytest.fail,)),
        (cleanup.test_a_pytest_outcome_in_the_check_stops_the_started_server, (pytest.skip,)),
        (cleanup.test_every_retried_server_is_stopped_before_the_next_one_starts, ()),
    ],
)
def test_cleanup_cases_pass_without_sigkill(tmp_path, monkeypatch, case, extra):
    names = ("SIGINT", "default_int_handler", "raise_signal", "signal")
    windows = SimpleNamespace(**{name: getattr(signal, name) for name in names})
    monkeypatch.setattr(cleanup, "signal", windows)
    case(tmp_path, monkeypatch, *extra)


def test_panel_tests_skip_before_starting_a_server_without_owner_proof(
    request, tmp_path, monkeypatch
):
    started = []
    monkeypatch.setattr("test_panel_refresh_functional.SHELL", "powershell")
    monkeypatch.setattr(own_port, "TABLES", (str(tmp_path / "no-proc"),))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(pytest.skip.Exception, match="cannot prove who owns the port"):
        request.getfixturevalue("panel")
    assert started == []


def test_a_port_that_stays_taken_gives_up_after_the_attempts(tmp_path):
    log = tmp_path / "server.log"
    started = []

    def launch(port):
        started.append(port)
        log.write_text("[Errno 98] address already in use")
        raise OSError("did not answer")

    with pytest.raises(AssertionError, match="no own port"):
        own_port.start_on_own_port(launch, log)
    assert len(started) == own_port.ATTEMPTS


def test_hub_starts_on_a_new_port_when_the_chosen_one_is_taken(tmp_path, monkeypatch):
    class Deaf(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server dispatch name
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass

    push = FakePush()
    push.start()
    stranger = ThreadingHTTPServer(("127.0.0.1", 0), Deaf)
    hub = HubProcess(tmp_path, 0, agent=(1, "a" * 40), push_origin=push.origin)
    with ExitStack() as stack:
        stack.callback(push.stop)
        stack.callback(stranger.server_close)
        stack.callback(hub.stop)
        taken = stranger.server_port
        hand_out(monkeypatch, taken)
        monkeypatch.setattr(
            "mlc.observability.hub_process.wait_until",
            lambda what, probe, _: wait_until(what, probe, 15),
        )
        start_hub(hub, push.subscription())
        assert hub.port != taken
        assert own_port.listens(hub.proc.pid, hub.port)


def test_a_closed_port_refuses_connections_and_cannot_be_taken():
    with own_port.closed_port() as port:
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), 1)
        with pytest.raises(OSError, match="in use"), socket.create_server(("127.0.0.1", port)):
            pass


def test_no_test_picks_a_port_by_itself():
    pattern = re.compile(r"def free_port|free_ports")
    found = [
        str(path.relative_to(TESTS))
        for path in TESTS.rglob("*.py")
        if path.name not in {"own_port.py", Path(__file__).name}
        and pattern.search(path.read_text())
    ]
    assert found == []


def test_no_test_binds_port_zero_outside_the_files_that_keep_the_socket_open():
    holders = {"own_port.py", "test_dashboard_check_functional.py", "test_power_wake.py"}
    pattern = re.compile(r"\.bind\(\([^()]*,\s*0\)\)")
    found = [
        str(path.relative_to(TESTS))
        for path in TESTS.rglob("*.py")
        if path.name not in holders and pattern.search(path.read_text())
    ]
    assert found == []
