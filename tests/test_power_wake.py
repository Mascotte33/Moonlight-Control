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
from mlc.power.inventory import host_vars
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


def test_unquoted_digit_mac_read_as_number_exits_2_and_says_to_quote(tmp_path, listener, capsys):
    inv = inventory(
        tmp_path,
        "laptops:\n  hosts:\n    laptop1:\n      ansible_host: 127.0.0.1\n"
        "      wol_mac: 10:20:30:40:50:59\n",
    )
    assert wake(inv, "laptop1", listener, free_port()) == 2
    assert "must be a quoted string" in capsys.readouterr().err
    listener.settimeout(0.3)
    with pytest.raises(TimeoutError):
        listener.recvfrom(1024)


@pytest.mark.parametrize(
    "text",
    [
        "- laptop1\n",
        "laptops: [unclosed\n",
        "",
        "laptops:\n  hosts: [laptop1]\n",
        "laptops: null\nothers:\n  children: [a]\n  vars: [x]\n",
    ],
    ids=["list-top", "bad-yaml", "empty", "hosts-list", "null-group-and-list-children"],
)
def test_malformed_inventory_exits_2_with_a_message(tmp_path, listener, capsys, text):
    assert wake(inventory(tmp_path, text), "laptop1", listener, free_port()) == 2
    err = capsys.readouterr().err
    assert err.startswith("mlc-power: ")
    assert "Traceback" not in err


def test_malformed_sibling_groups_do_not_hide_a_good_host(tmp_path, listener, serve_health):
    port = free_port()
    serve_health(port)
    inv = inventory(
        tmp_path,
        "broken: [1, 2]\nempty: null\nodd:\n  hosts:\n    laptop1: null\n"
        "laptops:\n  hosts:\n    laptop1:\n      ansible_host: 127.0.0.1\n"
        f"      wol_mac: '{MAC}'\n",
    )
    assert wake(inv, "laptop1", listener, port) == 0
    assert listener.recvfrom(1024)[0][6:12] == MAC_BYTES


def test_send_failure_exits_1_with_a_message(tmp_path, capsys):
    with pytest.raises(SystemExit) as done:
        main(
            [
                "wake",
                "laptop1",
                "--inventory",
                str(laptop_inventory(tmp_path)),
                "--broadcast",
                "256.0.0.1",
                "--timeout",
                "1",
            ]
        )
    assert done.value.code == 1
    assert "could not send to 256.0.0.1:9" in capsys.readouterr().err


def test_health_answering_500_is_not_awake(tmp_path, listener):
    class Broken(Health):
        def do_GET(self):  # noqa: N802 - http.server dispatch name
            self.send_response(500)
            self.end_headers()

    port = free_port()
    server = http.server.HTTPServer(("127.0.0.1", port), Broken)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert wake(laptop_inventory(tmp_path), "laptop1", listener, port, timeout=1.5) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_host_own_wol_mac_beats_a_later_groups_var(tmp_path, listener, serve_health):
    port = free_port()
    serve_health(port)
    inv = inventory(
        tmp_path,
        "laptops:\n  hosts:\n    l1:\n      ansible_host: 127.0.0.1\n"
        f"      wol_mac: '{MAC}'\n"
        "canary:\n  vars:\n    wol_mac: 'aa:bb:cc:dd:ee:99'\n    ansible_host: 10.9.9.9\n"
        "  hosts:\n    l1:\n",
    )
    assert wake(inv, "l1", listener, port) == 0
    assert listener.recvfrom(1024)[0][6:12] == MAC_BYTES


def test_group_vars_apply_by_depth_then_name_then_host_vars(tmp_path):
    inv = inventory(
        tmp_path,
        "all:\n  vars:\n    a: all\n    b: all\n    c: all\n    d: all\n"
        "  children:\n    zeta:\n      vars:\n        a: zeta\n        b: zeta\n"
        "      children:\n        deep:\n          vars:\n            a: deep\n"
        "          hosts:\n            l1:\n              d: own\n"
        "    alpha:\n      vars:\n        b: alpha\n        c: alpha\n"
        "      hosts:\n        l1:\n",
    )
    assert host_vars(inv, "l1") == {"a": "deep", "b": "zeta", "c": "alpha", "d": "own"}


@pytest.mark.parametrize("bad", ["nan", "inf", "-5", "0", "soon"])
def test_nonsense_timeout_exits_2_before_sending(tmp_path, listener, bad, capsys):
    with pytest.raises(SystemExit) as done:
        main(
            [
                "wake",
                "laptop1",
                "--inventory",
                str(laptop_inventory(tmp_path)),
                "--broadcast",
                "127.0.0.1",
                "--wol-port",
                str(listener.getsockname()[1]),
                "--timeout",
                bad,
            ]
        )
    assert done.value.code == 2
    assert "--timeout" in capsys.readouterr().err
    listener.settimeout(0.3)
    with pytest.raises(TimeoutError):
        listener.recvfrom(1024)


def test_agent_port_defaults_to_mlc_port(tmp_path, listener, serve_health, monkeypatch):
    port = free_port()
    serve_health(port)
    monkeypatch.setenv("MLC_PORT", str(port))
    with pytest.raises(SystemExit) as done:
        main(
            [
                "wake",
                "laptop1",
                "--inventory",
                str(laptop_inventory(tmp_path)),
                "--broadcast",
                "127.0.0.1",
                "--wol-port",
                str(listener.getsockname()[1]),
                "--timeout",
                "5",
            ]
        )
    assert done.value.code == 0
