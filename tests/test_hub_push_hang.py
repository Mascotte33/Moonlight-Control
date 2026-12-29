from __future__ import annotations

import json
import signal
import socket
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest
from hub_fake_agent import fake_agent
from hub_push_kit import row

from mlc.observability.alert_stack import ALERT_SECRET, HOST_LABEL
from mlc.observability.fake_push import FakePush
from mlc.observability.hub_process import HubProcess
from mlc.observability.ports import free_ports

HUNG = 12


def post(hub, path, body, token):
    request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
        f"http://127.0.0.1:{hub.port}{path}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as reply:  # noqa: S310 - fixed loopback URL
        return json.loads(reply.read() or b"null")


@pytest.fixture
def silent():
    with socket.create_server(("127.0.0.1", 0), backlog=64) as server:
        server.settimeout(5)
        yield server


@pytest.fixture
def hung_hub(silent, tmp_path):
    origin = f"http://127.0.0.1:{silent.getsockname()[1]}"
    fake = FakePush()
    phone = fake.subscription()
    phone["endpoint"] = origin + urlsplit(phone["endpoint"]).path
    with fake_agent(body={"ok": True}) as (agent, seen):
        (port,) = free_ports(1)
        hub = HubProcess(tmp_path, port, agent=(urlsplit(agent).port, "a" * 40), push_origin=origin)
        try:
            hub.start(phone)
            yield hub, (tmp_path / ALERT_SECRET).read_text(), seen
        finally:
            hub.stop()


def hang(pool, hub, secret, silent, count):
    calls = [
        pool.submit(post, hub, "/api/alertmanager", {"alerts": [row(fingerprint=f"f{n}")]}, secret)
        for n in range(count)
    ]
    return calls, [silent.accept()[0] for _ in range(count)]


def test_estop_passes_while_the_push_service_hangs(hung_hub, silent):
    hub, secret, seen = hung_hub
    with ThreadPoolExecutor(HUNG) as pool:
        calls, held = hang(pool, hub, secret, silent, HUNG)
        started = time.monotonic()
        reply = post(hub, f"/api/worker/command?worker={HOST_LABEL}", {"cmd": "estop"}, hub.token)
        took = time.monotonic() - started
        assert reply == {"ok": True}
        assert took < 1
        assert not any(call.done() for call in calls)
        assert [method for method, *_ in seen].count("POST") == 1
        for connection in held:
            connection.close()
        silent.close()


def test_sigterm_stops_the_hub_while_a_push_hangs(hung_hub, silent):
    hub, secret, _ = hung_hub
    with ThreadPoolExecutor(1) as pool:
        _, held = hang(pool, hub, secret, silent, 1)
        hub.stop()
        assert hub.proc.returncode in (0, -signal.SIGTERM)
        for connection in held:
            connection.close()
