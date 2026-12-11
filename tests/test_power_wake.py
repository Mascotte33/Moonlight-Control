import http.server
import socket
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

from mlc.power.cli import main
from mlc.power.magic_packet import MacAddressError, magic_packet

ROOT = Path(__file__).resolve().parents[1]
MAC = "aa:bb:cc:dd:ee:0f"
MAC_BYTES = bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0x0F])


@pytest.fixture
def listener():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(2)
    yield sock
    sock.close()


class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server dispatch name
        body = b'{"agent": "ok", "bot": "ok"}'
        self.send_response(200 if self.path == "/health" else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def serve_health():
    servers: list[http.server.HTTPServer] = []

    def start(port: int, after: float = 0.0) -> None:
        def run():
            time.sleep(after)
            server = http.server.HTTPServer(("127.0.0.1", port), Health)
            servers.append(server)
            server.serve_forever()

        threading.Thread(target=run, daemon=True).start()

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def inventory(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "inventory.yml"
    path.write_text(text)
    return path


def laptop_inventory(tmp_path: Path, mac: str | None = MAC) -> Path:
    mac_line = f"      wol_mac: '{mac}'\n" if mac else ""
    return inventory(
        tmp_path,
        "laptops:\n  hosts:\n    laptop1:\n      ansible_host: 127.0.0.1\n" + mac_line,
    )


def wake(inv: Path, host: str, listener, agent_port: int, timeout: float = 5) -> int:
    with pytest.raises(SystemExit) as done:
        main(
            [
                "wake",
                host,
                "--inventory",
                str(inv),
                "--broadcast",
                "127.0.0.1",
                "--wol-port",
                str(listener.getsockname()[1]),
                "--agent-port",
                str(agent_port),
                "--timeout",
                str(timeout),
            ]
        )
    return done.value.code


def test_magic_packet_is_six_ff_then_the_mac_sixteen_times():
    packet = magic_packet(MAC)
    assert len(packet) == 102
    assert packet == b"\xff" * 6 + MAC_BYTES * 16
    assert magic_packet("AA-BB-CC-DD-EE-0F") == packet
    assert magic_packet("aabbccddee0f") == packet


@pytest.mark.parametrize("bad", ["", "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:gg", "aa:bb-cc:dd:ee:0f"])
def test_malformed_mac_is_refused(bad):
    with pytest.raises(MacAddressError):
        magic_packet(bad)


def test_wake_sends_the_packet_and_waits_for_health(tmp_path, listener, serve_health):
    port = free_port()
    serve_health(port, after=1.0)
    started = time.monotonic()
    code = wake(laptop_inventory(tmp_path), "laptop1", listener, port, timeout=10)
    data, _ = listener.recvfrom(1024)
    assert code == 0
    assert data == b"\xff" * 6 + MAC_BYTES * 16
    assert time.monotonic() - started >= 1.0


def test_wake_exits_non_zero_when_health_never_answers(tmp_path, listener, capsys):
    started = time.monotonic()
    code = wake(laptop_inventory(tmp_path), "laptop1", listener, free_port(), timeout=1.5)
    elapsed = time.monotonic() - started
    assert code == 1
    assert listener.recvfrom(1024)[0] == b"\xff" * 6 + MAC_BYTES * 16
    assert 1.4 <= elapsed < 5
    assert "did not answer within 1.5 s" in capsys.readouterr().err


def test_host_without_wol_mac_exits_2_and_sends_nothing(tmp_path, listener, capsys):
    code = wake(laptop_inventory(tmp_path, mac=None), "laptop1", listener, free_port())
    assert code == 2
    assert "laptop1" in capsys.readouterr().err
    listener.settimeout(0.3)
    with pytest.raises(TimeoutError):
        listener.recvfrom(1024)


def test_missing_wol_mac_message_names_the_var(tmp_path, listener, capsys):
    wake(laptop_inventory(tmp_path, mac=None), "laptop1", listener, free_port())
    assert "has no wol_mac" in capsys.readouterr().err


def test_unknown_host_exits_2(tmp_path, listener, capsys):
    assert wake(laptop_inventory(tmp_path), "laptop9", listener, free_port()) == 2
    assert "laptop9" in capsys.readouterr().err


def test_malformed_wol_mac_exits_2_and_sends_nothing(tmp_path, listener):
    assert wake(laptop_inventory(tmp_path, mac="zz:zz"), "laptop1", listener, free_port()) == 2
    listener.settimeout(0.3)
    with pytest.raises(TimeoutError):
        listener.recvfrom(1024)


def test_wol_mac_from_group_vars_and_children_is_used(tmp_path, listener, serve_health):
    port = free_port()
    serve_health(port)
    inv = inventory(
        tmp_path,
        f"all:\n  children:\n    laptops:\n      vars:\n        wol_mac: '{MAC}'\n"
        "      hosts:\n        laptop2:\n          ansible_host: 127.0.0.1\n",
    )
    assert wake(inv, "laptop2", listener, port) == 0
    assert listener.recvfrom(1024)[0][6:12] == MAC_BYTES


def test_host_var_overrides_group_var(tmp_path, listener, serve_health):
    port = free_port()
    serve_health(port)
    inv = inventory(
        tmp_path,
        "laptops:\n  vars:\n    wol_mac: '00:00:00:00:00:01'\n  hosts:\n    laptop3:\n"
        f"      ansible_host: 127.0.0.1\n      wol_mac: '{MAC}'\n",
    )
    assert wake(inv, "laptop3", listener, port) == 0
    assert listener.recvfrom(1024)[0][6:12] == MAC_BYTES


def test_mlc_power_is_a_project_script():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["mlc-power"] == "mlc.power.cli:main"


def test_installed_entry_point_exits_2_without_wol_mac(tmp_path):
    exe = Path(sys.executable).parent / "mlc-power"
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(exe), "wake", "laptop1", "--inventory", str(laptop_inventory(tmp_path, mac=None))],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 2
    assert "has no wol_mac" in done.stderr
