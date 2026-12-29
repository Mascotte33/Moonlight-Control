import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx
import pytest
from command_socket_server import CommandSocketServer, json_reply
from hung_agent import build

FLOOD = 45
ESTOP_WITHIN_S = 1.0
EXIT_WITHIN_S = 10.0
START_ATTEMPTS = 5
LAUNCHER = Path(__file__).with_name("hung_agent.py")
TOKEN = secrets.token_hex(32)
HANG_SOURCES = {
    "/health": "state",
    "/state": "state",
    "/ws/state": "state",
    "/metrics": "state",
    "/logs": "log",
    "/screenshot": "capture",
    "/openapi.json": "none",
    "/docs": "none",
    "/docs/oauth2-redirect": "none",
    "/redoc": "none",
    "/dashboard": "none",
}


def paths(routes):
    for route in routes:
        if hasattr(route, "original_router"):
            yield from paths(route.original_router.routes)
        else:
            yield route.path


def routes():
    return sorted(set(paths(build(Path("/nonexistent"), TOKEN).routes)) - {"/command"})


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request_bytes(path):
    head = [f"GET {path} HTTP/1.1", "Host: 127.0.0.1", f"Authorization: Bearer {TOKEN}"]
    if path.startswith("/ws/"):
        head += [
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
            "Sec-WebSocket-Version: 13",
        ]
    return ("\r\n".join(head) + "\r\n\r\n").encode()


@contextmanager
def flood(port, paths):
    with ExitStack() as stack:
        for path in paths:
            for _ in range(FLOOD):
                sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), 5))
                sock.sendall(request_bytes(path))
        time.sleep(0.5)
        yield


@contextmanager
def hung_agent(root):
    os.mkfifo(root / "state.fifo")
    os.mkfifo(root / "log.fifo")
    for _ in range(START_ATTEMPTS):
        port = free_port()
        proc = subprocess.Popen(  # noqa: S603 - this interpreter on a fixed launcher, no shell
            [sys.executable, str(LAUNCHER), str(root), TOKEN, str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=LAUNCHER.parent,
        )
        try:
            if answers_with_our_token(proc, port):
                yield proc, port
                return
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)
    pytest.fail(f"agent did not get its own port in {START_ATTEMPTS} attempts")


def answers_with_our_token(proc, port):
    deadline = time.monotonic() + 20
    with httpx.Client(trust_env=False, timeout=5) as client:
        while proc.poll() is None:
            try:
                response = client.get(
                    f"http://127.0.0.1:{port}/openapi.json",
                    headers={"Authorization": f"Bearer {TOKEN}"},
                )
                return response.status_code == 200
            except httpx.TransportError:
                assert time.monotonic() < deadline, "agent did not start"
                time.sleep(0.05)
    return False


def estop_and_exit(ipc_root, port, proc, paths):
    with (
        CommandSocketServer(
            f"ipc://{ipc_root}/command",
            lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True}),
        ) as bot,
        flood(port, paths),
    ):
        started = time.monotonic()
        with httpx.Client(trust_env=False, timeout=5) as client:
            response = client.post(
                f"http://127.0.0.1:{port}/command",
                json={"cmd": "estop"},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
        elapsed = time.monotonic() - started
        assert response.status_code == 200, response.text
        assert response.json()["ok"] is True
        assert [r["cmd"] for r in bot.received] == ["estop"]
        assert elapsed < ESTOP_WITHIN_S, f"estop took {elapsed:.2f} s"
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(EXIT_WITHIN_S)
        except subprocess.TimeoutExpired:
            pytest.fail(f"agent ignored SIGTERM for {EXIT_WITHIN_S} s with hung routes")


def test_port_taken_by_another_agent_is_not_reused(ipc_root, monkeypatch):
    other = ipc_root / "other"
    other.mkdir()
    with hung_agent(other) as (_, taken):
        ports = iter([taken, free_port()])
        monkeypatch.setitem(globals(), "free_port", lambda: next(ports))
        monkeypatch.setitem(globals(), "TOKEN", secrets.token_hex(32))
        with hung_agent(ipc_root) as (proc, port):
            assert port != taken
            estop_and_exit(ipc_root, port, proc, ["/metrics"])


def test_every_route_has_a_hang_source():
    assert routes() == sorted(HANG_SOURCES)


@pytest.mark.parametrize("path", routes())
def test_estop_reaches_bot_while_route_hangs(ipc_root, path):
    with hung_agent(ipc_root) as (proc, port):
        estop_and_exit(ipc_root, port, proc, [path])


def test_estop_reaches_bot_while_every_route_hangs(ipc_root):
    with hung_agent(ipc_root) as (proc, port):
        estop_and_exit(ipc_root, port, proc, routes())
