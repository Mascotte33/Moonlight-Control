import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mlc.agent.app import create_app
from mlc.agent.auth import WS_AUTH_PROTOCOL
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "ft225-" + "q" * 40


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    return TestClient(create_app(path, token=TOKEN))


@pytest.mark.parametrize(
    "offered",
    [[WS_AUTH_PROTOCOL, TOKEN], ["x", WS_AUTH_PROTOCOL, TOKEN], [WS_AUTH_PROTOCOL, TOKEN, "extra"]],
)
def test_subprotocol_token_accepted_and_never_echoed(client, offered):
    with client.websocket_connect("/ws/state", subprotocols=offered) as ws:
        assert ws.accepted_subprotocol == WS_AUTH_PROTOCOL
        assert ws.receive_json()["status"] == "ok"


@pytest.mark.parametrize(
    "offered",
    [
        [WS_AUTH_PROTOCOL, WS_AUTH_PROTOCOL, TOKEN],
        [WS_AUTH_PROTOCOL, TOKEN.upper()],
        [WS_AUTH_PROTOCOL, TOKEN + "0"],
        [WS_AUTH_PROTOCOL, "", TOKEN],
    ],
)
def test_subprotocol_token_must_directly_follow_the_marker_exactly(client, offered):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/ws/state", subprotocols=offered):
            pass
    assert refused.value.code == 1008


def test_right_subprotocol_wins_over_a_wrong_authorization_header(client):
    headers = {"Authorization": "Bearer " + "a" * 64}
    with client.websocket_connect(
        "/ws/state", subprotocols=[WS_AUTH_PROTOCOL, TOKEN], headers=headers
    ) as ws:
        assert ws.accepted_subprotocol == WS_AUTH_PROTOCOL


def test_subprotocol_does_not_open_http_routes(client):
    reply = client.get("/state", headers={"Sec-WebSocket-Protocol": f"{WS_AUTH_PROTOCOL}, {TOKEN}"})
    assert reply.status_code == 401


def test_dashboard_prefix_does_not_make_websockets_public(client):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/dashboard/"):
            pass
    assert refused.value.code == 1008
