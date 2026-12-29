from __future__ import annotations

import json
import signal
import subprocess
import sys
import urllib.error
import urllib.request

import pytest
from hub_push_kit import row, start_hub
from own_port import closed_port

from mlc.observability import hub_process
from mlc.observability.errors import FaultSimError
from mlc.observability.fake_push import FakePush
from mlc.observability.hub_process import HubProcess


@pytest.fixture
def running(tmp_path):
    push = FakePush()
    push.start()
    with closed_port() as agent_port:
        hub = HubProcess(tmp_path, 0, agent=(agent_port, "a" * 40), push_origin=push.origin)
        try:
            yield hub, push
        finally:
            hub.stop()
            push.stop()


def post_alert(hub, secret):
    request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
        f"http://127.0.0.1:{hub.port}/api/alertmanager",
        data=json.dumps({"alerts": [row()]}).encode(),
        headers={"Authorization": f"Bearer {secret}"},
    )
    with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310 - fixed loopback URL
        return reply.status


def test_the_real_hub_pushes_an_alert_and_stops_on_sigterm(running, tmp_path):
    hub, push = running
    start_hub(hub, push.subscription())
    secret = (tmp_path / "hub_alert_secret").read_text()
    assert post_alert(hub, secret) == 200
    assert push.told("firing", "MlcNoBot")
    with pytest.raises(urllib.error.HTTPError, match="401"):
        post_alert(hub, hub.token)
    hub.stop()
    assert hub.proc.returncode in (0, -signal.SIGTERM)
    log = (tmp_path / "hub.log").read_text()
    for hidden in (secret, hub.token, "a" * 40):
        assert hidden not in log


def test_a_phone_the_hub_refuses_fails_the_simulation(running, tmp_path):
    hub, push = running
    with pytest.raises(FaultSimError, match="refused the fake phone"):
        start_hub(hub, push.subscription() | {"endpoint": "https://evil.example/x"})


def test_a_hub_that_ignores_sigterm_is_killed_and_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(hub_process, "STOP_S", 0.3)
    hub = HubProcess(tmp_path, 1, agent=(2, "t"), push_origin="http://127.0.0.1:3")
    hub.stop()
    code = (
        "import signal,time; signal.signal(15, signal.SIG_IGN); "
        "print('up', flush=True); time.sleep(60)"
    )
    hub.proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", code], stdout=subprocess.PIPE
    )
    assert hub.proc.stdout.readline() == b"up\n"
    with pytest.raises(FaultSimError, match="ignored SIGTERM"):
        hub.stop()
    assert hub.proc.returncode == -signal.SIGKILL
    hub.proc.stdout.close()
