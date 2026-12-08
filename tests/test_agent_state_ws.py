import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mlc.agent.app import create_app
from mlc.agent.state_ws import SLOW_CLIENT, state_ws_router
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "ws-" + "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def state_path(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    return path


@pytest.fixture
def client(state_path):
    return TestClient(create_app(state_path, token=TOKEN, stream_interval_s=0.01))


def test_first_message_equals_get_state(client):
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        first = ws.receive_json()
    assert first == client.get("/state", headers=AUTH).json()
    assert first["status"] == "ok"
    assert first["snapshot"]["bot"]["live_mode"] is False


def test_pushes_every_status_change(client, state_path):
    bot = FakeBot()
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        assert ws.receive_json()["status"] == "ok"
        fresh = bot.step()
        write_state_file(state_path, fresh)
        assert ws.receive_json() == {"status": "ok", "snapshot": fresh}
        old = bot.step(now=time.time() - 60)
        write_state_file(state_path, old)
        assert ws.receive_json() == {"status": "stale", "snapshot": old}
        state_path.write_text("{not json")
        assert ws.receive_json() == {"status": "invalid", "snapshot": None}
        state_path.unlink()
        assert ws.receive_json() == {"status": "no_bot", "snapshot": None}
        write_state_file(state_path, bot.step())
        assert ws.receive_json()["status"] == "ok"


def test_stale_without_a_file_change_is_pushed(state_path):
    write_state_file(state_path, FakeBot().step(now=time.time() - 4.0))
    client = TestClient(create_app(state_path, token=TOKEN, stream_interval_s=0.01))
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        assert ws.receive_json()["status"] == "ok"
        second = ws.receive_json()
    assert second["status"] == "stale"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong" + "x" * 40},
        {"Authorization": f"Bearer {TOKEN[:-1]}"},
        {"Authorization": TOKEN},
        {"Authorization": f"Basic {TOKEN}"},
    ],
)
def test_rejects_connection_without_valid_token(client, headers):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/state", headers=headers) as ws:
            ws.receive_json()
    assert exc.value.code == 1008


class FakeSocket:
    def __init__(self, hang_on_send: bool = False) -> None:
        self.hang_on_send = hang_on_send
        self.sent: list[dict] = []
        self.closed: int | None = None
        self.gone = asyncio.Event()

    async def accept(self) -> None:
        return None

    async def receive(self) -> dict:
        await self.gone.wait()
        return {"type": "websocket.disconnect", "code": 1001}

    async def send_json(self, payload: dict) -> None:
        if self.hang_on_send:
            await asyncio.Event().wait()
        self.sent.append(payload)

    async def close(self, code: int = 1000) -> None:
        self.closed = code


def endpoint(read_payload, **kwargs):
    return state_ws_router(read_payload, **kwargs).routes[0].endpoint


def test_sends_only_on_change():
    reads = []

    def read_payload() -> dict:
        reads.append(1)
        return {"status": "ok", "snapshot": {"n": 1 if len(reads) < 20 else 2}}

    async def scenario() -> FakeSocket:
        sock = FakeSocket()
        task = asyncio.create_task(endpoint(read_payload, interval_s=0.001)(sock))
        while len(reads) < 30:
            await asyncio.sleep(0.005)
        sock.gone.set()
        await asyncio.wait_for(task, 2)
        return sock

    sock = asyncio.run(scenario())
    assert [m["snapshot"]["n"] for m in sock.sent] == [1, 2]


def test_slow_client_is_dropped_and_does_not_hold_up_others():
    counter = {"n": 0}

    def read_payload() -> dict:
        counter["n"] += 1
        return {"status": "ok", "snapshot": {"n": counter["n"]}}

    async def scenario() -> tuple[FakeSocket, FakeSocket, bool]:
        handler = endpoint(read_payload, interval_s=0.005, send_timeout_s=0.2)
        slow, fast = FakeSocket(hang_on_send=True), FakeSocket()
        slow_task = asyncio.create_task(handler(slow))
        fast_task = asyncio.create_task(handler(fast))
        await asyncio.sleep(0.15)
        during = len(fast.sent)
        await asyncio.wait_for(slow_task, 2)
        fast.gone.set()
        await asyncio.wait_for(fast_task, 2)
        return slow, fast, during > 5

    slow, fast, fast_kept_going = asyncio.run(scenario())
    assert slow.closed == SLOW_CLIENT
    assert slow.sent == []
    assert fast_kept_going
    assert fast.closed is None


def test_disconnected_client_ends_its_stream_without_error():
    async def scenario() -> FakeSocket:
        sock = FakeSocket()
        task = asyncio.create_task(endpoint(lambda: {"status": "no_bot", "snapshot": None})(sock))
        await asyncio.sleep(0.05)
        sock.gone.set()
        await asyncio.wait_for(task, 2)
        return sock

    sock = asyncio.run(scenario())
    assert sock.sent == [{"status": "no_bot", "snapshot": None}]
