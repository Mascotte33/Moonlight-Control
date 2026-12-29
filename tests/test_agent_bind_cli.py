import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from own_port import closed_port, start_on_own_port

AGENT = [sys.executable, "-c", "from mlc.agent.app import main; main()"]


def listening_addresses(port: int) -> set[str]:
    found = set()
    for table, width in (("/proc/net/tcp", 8), ("/proc/net/tcp6", 32)):
        for row in Path(table).read_text().splitlines()[1:]:
            local, state = row.split()[1], row.split()[3]
            host_hex, port_hex = local.split(":")
            if state == "0A" and int(port_hex, 16) == port:
                raw = bytes.fromhex(host_hex)
                if width == 8:
                    found.add(socket.inet_ntop(socket.AF_INET, raw[::-1]))
                else:
                    words = b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4))
                    found.add(socket.inet_ntop(socket.AF_INET6, words))
    return found


def agent_env(tmp_path, bind: str | None, port: int) -> dict:
    env = {
        **os.environ,
        "MLC_STATE_FILE": str(tmp_path / "state.json"),
        "MLC_PORT": str(port),
        "MLC_TOKEN": "b" * 40,
    }
    env.pop("MLC_BIND", None)
    if bind is not None:
        env["MLC_BIND"] = bind
    return env


@pytest.mark.parametrize("bind", ["0.0.0.0", "::", "", "192.168.1.10", "localhost"])  # noqa: S104 refused inputs
def test_agent_refuses_to_start_on_a_non_tailscale_bind(tmp_path, bind):
    with closed_port() as port:
        result = subprocess.run(  # noqa: S603
            AGENT, env=agent_env(tmp_path, bind, port), capture_output=True, text=True, timeout=30
        )
        assert result.returncode != 0
        assert "refused" in result.stderr or "not an IP address" in result.stderr
        assert listening_addresses(port) == set()


@pytest.mark.parametrize("bind", [None, "127.0.0.1"])
def test_agent_listens_on_loopback_only(tmp_path, bind):
    log = tmp_path / "agent.log"

    def launch(port):
        with log.open("w") as sink:
            return subprocess.Popen(  # noqa: S603
                AGENT,
                env=agent_env(tmp_path, bind, port),
                stdout=subprocess.DEVNULL,
                stderr=sink,
            )

    proc, port = start_on_own_port(launch, log)
    try:
        body = None
        deadline = time.monotonic() + 20
        while body is None and time.monotonic() < deadline:
            try:
                url = f"http://127.0.0.1:{port}/health"
                with urllib.request.urlopen(url, timeout=1) as r:  # noqa: S310
                    body = json.loads(r.read())
            except OSError:
                time.sleep(0.1)
        assert body == {"agent": "ok", "bot": "no_bot"}
        assert listening_addresses(port) == {"127.0.0.1"}
    finally:
        proc.terminate()
        proc.wait(timeout=10)
