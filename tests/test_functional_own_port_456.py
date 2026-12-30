import inspect
import socket
from contextlib import contextmanager

import httpx
import own_port
import pytest
from e2e.conftest import run_stack
from test_agent_end_to_end import wait_for
from test_observability_hub_webhook import alertmanager_bin, running_alertmanager  # noqa: F401
from test_panel_refresh_functional import SHELL, panel, request

from mlc.observability.fake_stack import FakeStack


@contextmanager
def taken_port(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as stranger:
        taken = stranger.getsockname()[1]
        handed = [taken]
        real = own_port.free_port
        monkeypatch.setattr(own_port, "free_port", lambda: handed.pop() if handed else real())
        yield taken
        assert handed == []


def test_alertmanager_moves_off_a_taken_port(tmp_path, monkeypatch, alertmanager_bin):  # noqa: F811
    config = tmp_path / "alertmanager.yml"
    config.write_text("route:\n  receiver: none\nreceivers:\n  - name: none\n")
    with (
        taken_port(monkeypatch) as taken,
        running_alertmanager(alertmanager_bin, config, tmp_path / "data") as (port, _),
    ):
        assert port != taken


@pytest.mark.skipif(SHELL is None, reason="PowerShell is not installed")
def test_panel_moves_off_a_taken_port(tmp_path, monkeypatch):
    with taken_port(monkeypatch) as taken:
        served = inspect.unwrap(panel)(tmp_path, 300)
        url, _ = next(served)
        try:
            assert not url.endswith(f":{taken}")
            assert request(url + "/status.json") == (200, b"{}")
        finally:
            served.close()


def test_fake_stack_moves_off_a_taken_port_and_releases_on_stop(ipc_root, monkeypatch):
    stack = FakeStack(ipc_root, 0)

    def launch(port):
        stack.port = port
        if stack.procs:
            stack.start_agent()
        else:
            stack.start()
        return stack.procs["agent"]

    with taken_port(monkeypatch) as taken:
        monkeypatch.setattr(
            "mlc.observability.fake_stack.wait_until",
            _short_wait,
        )
        try:
            _, port = own_port.start_on_own_port(launch, ipc_root / "agent.log")
            assert port != taken
            assert stack.state()["snapshot"]["bot"]["live_mode"] is False
            stack.command("stop")
            assert stack.releases() == 1
        finally:
            stack.stop()


def _short_wait(what, probe, _):
    from mlc.observability.waiting import wait_until

    return wait_until(what, probe, 15)


def test_e2e_stack_moves_off_a_taken_port_and_relaunches_there(monkeypatch):
    with taken_port(monkeypatch) as taken, contextmanager(run_stack)(False) as stack:
        assert not stack.url.endswith(f":{taken}")
        auth = {"Authorization": f"Bearer {stack.token}"}
        agent = stack.procs[1]
        agent.kill()
        agent.wait(5)
        stack.relaunch_agent()

        def health():
            try:
                reply = httpx.get(f"{stack.url}/health", headers=auth, trust_env=False)
            except httpx.TransportError:
                return False
            return reply.status_code == 200

        wait_for("the relaunched agent", health)
