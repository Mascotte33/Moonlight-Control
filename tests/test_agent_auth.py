import hmac

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

from mlc.agent import auth
from mlc.agent.app import create_app
from mlc.agent.auth import MIN_TOKEN_LENGTH, TokenError, bearer_matches, load_token
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "s3cret-" + "x" * 40
REAL_COMPARE = hmac.compare_digest


def bearer(value: str) -> dict:
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, FakeBot().step())
    return create_app(path, token=TOKEN)


def add_later_routes(app) -> None:
    @app.get("/later/{item}")
    def later(item: str) -> dict:
        return {"item": item}

    @app.post("/later-command")
    def later_command() -> dict:
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        await socket.send_json({"hello": True})
        await socket.close()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        bearer("wrong" + "x" * 40),
        bearer(TOKEN[:-1]),
        bearer(""),
        {"Authorization": TOKEN},
        {"Authorization": f"Basic {TOKEN}"},
        {"X-Token": TOKEN},
    ],
)
def test_state_refuses_missing_or_wrong_token(app, headers):
    response = TestClient(app).get("/state", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in response.text
    assert TOKEN not in str(response.headers)


def test_state_answers_with_the_token(app):
    response = TestClient(app).get("/state", headers=bearer(TOKEN))
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert TOKEN not in response.text


def test_bearer_scheme_is_case_insensitive(app):
    response = TestClient(app).get("/state", headers={"Authorization": f"bearer {TOKEN}"})
    assert response.status_code == 200


def test_health_stays_open_without_token(app):
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json()["agent"] == "ok"


def test_only_get_health_is_public(app):
    client = TestClient(app)
    assert client.get("/health/").status_code == 401
    assert client.get("/healthz").status_code == 401
    assert client.get("/does-not-exist").status_code == 401


def test_comparison_uses_compare_digest(monkeypatch, app):
    calls = []

    def spy(a, b):
        calls.append((a, b))
        return REAL_COMPARE(a, b)

    monkeypatch.setattr(auth.hmac, "compare_digest", spy)
    assert TestClient(app).get("/state", headers=bearer("y" * 47)).status_code == 401
    assert calls == [(b"y" * 47, TOKEN.encode())]


def test_bearer_matches_rejects_non_ascii_without_raising():
    assert not bearer_matches("Bearer zażółć" + "x" * 40, TOKEN)
    assert not bearer_matches(None, TOKEN)


def probe_path(route) -> str:
    path = route.path
    for name in route.param_convertors:
        path = path.replace("{" + name + "}", "p").replace("{" + name + ":path}", "p")
    return path


def test_every_route_but_health_requires_the_token(app):
    add_later_routes(app)
    client = TestClient(app)
    http_routes = [r for r in app.routes if isinstance(r, Route)]
    ws_routes = [r for r in app.routes if isinstance(r, WebSocketRoute)]
    assert {"/state", "/health", "/later/{item}", "/later-command"} <= {r.path for r in http_routes}
    assert ws_routes
    for route in http_routes:
        for method in sorted(route.methods - {"HEAD"}):
            response = client.request(method, probe_path(route))
            if route.path == "/health":
                assert response.status_code == 200
            else:
                assert response.status_code == 401, (method, route.path)
    for route in ws_routes:
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect(probe_path(route)):
                pass
        assert refused.value.code == auth.POLICY_VIOLATION


def test_routes_added_later_answer_with_the_token(app):
    add_later_routes(app)
    client = TestClient(app)
    assert client.get("/later/a", headers=bearer(TOKEN)).json() == {"item": "a"}
    with client.websocket_connect("/ws", headers=bearer(TOKEN)) as socket:
        assert socket.receive_json() == {"hello": True}


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "not set"),
        ({"MLC_TOKEN": ""}, "not set"),
        ({"MLC_TOKEN": "a" * (MIN_TOKEN_LENGTH - 1)}, "too short"),
        ({"MLC_TOKEN": "a b" * 20}, "without spaces"),
        ({"MLC_TOKEN": "ż" * 40}, "ASCII"),
    ],
)
def test_load_token_refuses_unset_short_or_odd_tokens(env, message):
    with pytest.raises(TokenError, match=message) as refused:
        load_token(env)
    if env.get("MLC_TOKEN"):
        assert env["MLC_TOKEN"] not in str(refused.value)


def test_load_token_accepts_32_characters():
    assert load_token({"MLC_TOKEN": "k" * MIN_TOKEN_LENGTH}) == "k" * MIN_TOKEN_LENGTH
