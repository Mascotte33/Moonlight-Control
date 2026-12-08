import json
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "fn-ws-" + "k" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def agent(tmp_path):
    path = tmp_path / "state.json"
    bot = FakeBot()
    write_state_file(path, bot.step())
    stop = threading.Event()

    def publish() -> None:
        while not stop.is_set():
            write_state_file(path, bot.step())
            stop.wait(0.05)

    writer = threading.Thread(target=publish, daemon=True)
    writer.start()
    port = free_port()
    app = create_app(path, token=TOKEN, stream_interval_s=0.02, stream_send_timeout_s=1.0)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    yield {"port": port, "path": path, "stop": stop}
    stop.set()
    server.should_exit = True
    thread.join(10)
    assert not thread.is_alive()


def get_state(port: int) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/state", headers=AUTH)  # noqa: S310 - fixed 127.0.0.1 test server
    with urllib.request.urlopen(req, timeout=2) as r:  # noqa: S310 - fixed 127.0.0.1 test server
        return json.loads(r.read())


def receive_n(ws, n: int) -> list[dict]:
    return [json.loads(ws.recv(timeout=2)) for _ in range(n)]


def test_stream_carries_get_state_payload_over_real_server(agent):
    with connect(f"ws://127.0.0.1:{agent['port']}/ws/state", additional_headers=AUTH) as ws:
        messages = receive_n(ws, 5)
    http = get_state(agent["port"])
    assert all(set(m) == set(http) == {"status", "snapshot"} for m in messages)
    assert all(m["status"] == "ok" for m in messages)
    assert len({m["snapshot"]["ts"] for m in messages}) == len(messages)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope" + "n" * 40}])
def test_real_server_refuses_handshake_without_token(agent, headers):
    with pytest.raises(InvalidStatus) as exc:
        with connect(f"ws://127.0.0.1:{agent['port']}/ws/state", additional_headers=headers):
            pass
    assert exc.value.response.status_code == 403
    assert TOKEN.encode() not in exc.value.response.body


def handshake_and_never_read(port: int) -> socket.socket:
    raw = socket.socket()
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    raw.connect(("127.0.0.1", port))
    raw.sendall(
        (
            "GET /ws/state HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            f"Sec-WebSocket-Version: 13\r\nAuthorization: Bearer {TOKEN}\r\n\r\n"
        ).encode()
    )
    return raw


def test_stalled_and_vanished_clients_do_not_affect_others(agent):
    port = agent["port"]
    stalled = [handshake_and_never_read(port) for _ in range(3)]
    for _ in range(3):
        gone = socket.create_connection(("127.0.0.1", port))
        gone.sendall(
            (
                "GET /ws/state HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n"
                f"Authorization: Bearer {TOKEN}\r\n\r\n"
            ).encode()
        )
        gone.close()
    try:
        with connect(f"ws://127.0.0.1:{port}/ws/state", additional_headers=AUTH) as ws:
            started = time.monotonic()
            messages = receive_n(ws, 40)
            elapsed = time.monotonic() - started
            t0 = time.monotonic()
            http = get_state(port)
            http_s = time.monotonic() - t0
    finally:
        for raw in stalled:
            raw.close()
    assert elapsed < 6
    assert http_s < 1
    assert http["status"] == "ok"
    assert len({m["snapshot"]["ts"] for m in messages}) == 40
    assert time.time() - json.loads(agent["path"].read_text())["ts"] < 1
