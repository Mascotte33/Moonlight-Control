import hmac
import secrets

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mlc.hub.app import create_app
from mlc.hub.poll import FleetPoller

HUB_TOKEN = secrets.token_hex(32)


@pytest.fixture
def client():
    app = create_app(FleetPoller([], "a" * 32), hub_token=HUB_TOKEN)
    return TestClient(app)


GOOD = {"Authorization": f"Bearer {HUB_TOKEN}"}


def test_fleet_answers_with_the_hub_token(client):
    reply = client.get("/api/fleet", headers=GOOD)
    assert reply.status_code == 200
    assert reply.json() == {"workers": []}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": f"Bearer {secrets.token_hex(32)}"},
        {"Authorization": f"Basic {HUB_TOKEN}"},
        {"Authorization": HUB_TOKEN},
        {"Authorization": f"Bearer {HUB_TOKEN[:-1]}"},
    ],
)
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/fleet"),
        ("POST", "/api/fleet"),
        ("GET", "/health"),
        ("GET", "/"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
        ("GET", "/redoc"),
        ("GET", "/api/fleet/"),
        ("POST", "/command"),
    ],
)
def test_every_path_is_401_without_the_hub_token(client, headers, method, path):
    reply = client.request(method, path, headers=headers)
    assert reply.status_code == 401
    assert reply.headers["www-authenticate"] == "Bearer"


def test_websocket_is_refused_without_the_hub_token(client):
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect("/api/fleet"):
        pass
    assert closed.value.code == 1008


def test_only_the_fleet_read_exists(client):
    assert client.post("/api/fleet", headers=GOOD).status_code == 405
    for path in ("/command", "/docs", "/openapi.json", "/redoc", "/health"):
        assert client.get(path, headers=GOOD).status_code == 404


def test_token_is_compared_in_constant_time(client, monkeypatch):
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr("mlc.agent.auth.hmac.compare_digest", spy)
    client.get("/api/fleet", headers=GOOD)
    client.get("/api/fleet", headers={"Authorization": "Bearer nope"})
    assert calls == [(HUB_TOKEN.encode(), HUB_TOKEN.encode()), (b"nope", HUB_TOKEN.encode())]


def test_lifespan_scope_passes_through():
    app = create_app(FleetPoller([], "a" * 32), hub_token=HUB_TOKEN)
    with TestClient(app) as started:
        assert started.get("/api/fleet", headers=GOOD).status_code == 200
