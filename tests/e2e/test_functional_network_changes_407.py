import os
import subprocess
import sys

import conftest
import pytest

PROBE = """
import socket, subprocess, sys

def netlink():
    try:
        socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0).close()
    except PermissionError:
        return "refused"
    return "open"

if sys.argv[1:] == ["child"]:
    print(netlink())
    raise SystemExit(0)

server = socket.create_server(("127.0.0.1", 0))
socket.create_connection(server.getsockname(), timeout=5).close()
left, right = socket.socketpair()
socket.socket(socket.AF_UNIX).close()
print(netlink())
sys.stdout.flush()
subprocess.run([sys.executable, __file__, "child"], check=True)
raise SystemExit(7)
"""


def test_the_wrapper_refuses_only_netlink_and_children_inherit_it(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE)
    result = subprocess.run(  # noqa: S603 - fixed probe written by this test
        [conftest.NO_NETLINK, str(probe)],
        env={**os.environ, "E2E_REAL_NODE": sys.executable},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.stdout.split() == ["refused", "refused"], result.stderr
    assert result.returncode == 7


@pytest.mark.parametrize("earlier_calls", [0, 2])
def test_setting_up_again_never_points_the_wrapper_at_itself(monkeypatch, earlier_calls):
    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", sys.executable)
    monkeypatch.delenv("E2E_REAL_NODE", raising=False)
    for _ in range(earlier_calls + 1):
        conftest.keep_browsers_blind_to_network_changes()
    assert os.environ["E2E_REAL_NODE"] == sys.executable
    assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == conftest.NO_NETLINK
