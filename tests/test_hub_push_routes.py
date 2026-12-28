from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from hub_push_kit import make_sender, row

from mlc.hub.app import create_app
from mlc.hub.poll import FleetPoller
from mlc.hub.push_config import Push
from mlc.observability.fake_push import FakePush

HUB_TOKEN = "hub-token"  # noqa: S105 - test value
HUB = {"Authorization": "Bearer hub-token"}
ALERTS = {"Authorization": "Bearer alert-secret"}
LOCAL = ("127.0.0.1", 5000)


@pytest.fixture
def push():
    fake = FakePush()
    fake.start()
    yield fake
    fake.stop()


@pytest.fixture
def hub(push, tmp_path):
    sender = make_sender(push, tmp_path)

    def client(address=LOCAL, configured=True):
        app = create_app(
            FleetPoller([], "agent-token", 1.0),
            hub_token=HUB_TOKEN,
            push=Push(sender, "alert-secret") if configured else None,
        )
        return TestClient(app, client=address)

    client.sender = sender
    return client


def tell(client, *rows, headers=ALERTS):
    return client.post("/api/alertmanager", json={"alerts": list(rows)}, headers=headers)


def test_a_subscribed_phone_gets_firing_and_resolved(hub, push):
    client = hub()
    assert client.get("/api/push/key", headers=HUB).json() == {"key": hub.sender.key.public}
    phone = push.subscription() | {"expirationTime": None}
    assert client.post("/api/push/subscribe", json=phone, headers=HUB).status_code == 201
    assert tell(client, row("firing")).status_code == 200
    assert tell(client, row("resolved")).status_code == 200
    assert [(m["status"], m["worker"], m["alert"]) for m in push.messages] == [
        ("firing", "worker-1", "MlcNoBot"),
        ("resolved", "worker-1", "MlcNoBot"),
    ]
    gone = client.post("/api/push/unsubscribe", json={"endpoint": phone["endpoint"]}, headers=HUB)
    assert gone.status_code == 204
    assert tell(client, row("firing", fingerprint="f2")).status_code == 503
    assert len(push.messages) == 2


@pytest.mark.parametrize("path", ["key", "subscribe", "unsubscribe"])
@pytest.mark.parametrize("headers", [{}, ALERTS, {"Authorization": "Bearer agent-token"}])
def test_push_routes_need_the_hub_token(hub, path, headers):
    method = "GET" if path == "key" else "POST"
    assert hub().request(method, f"/api/push/{path}", headers=headers).status_code == 401
    assert hub.sender.subscriptions.all() == []


@pytest.mark.parametrize("headers", [{}, HUB, {"Authorization": "Bearer wrong"}])
def test_alerts_need_the_alert_secret(hub, push, headers):
    assert tell(hub(), row(), headers=headers).status_code == 401
    assert push.requests == []


@pytest.mark.parametrize("address", [("100.64.0.7", 5000), ("127.0.0.2", 5000), ("::1", 5000)])
def test_alerts_from_another_address_are_refused(hub, address):
    assert tell(hub(address), row()).status_code == 403


@pytest.mark.parametrize("name", ["X-Forwarded-For", "Forwarded", "Tailscale-User-Login"])
def test_alerts_through_the_tailscale_proxy_are_refused(hub, name):
    assert tell(hub(), row(), headers=ALERTS | {name: "127.0.0.1"}).status_code == 403


def test_the_alert_secret_opens_nothing_else(hub):
    assert hub().get("/api/fleet", headers=ALERTS).status_code == 401


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"3", b"{}", b'{"alerts": {}}', b"[" * 90_000])
def test_a_malformed_call_is_refused(hub, body):
    reply = hub().post("/api/alertmanager", content=body, headers=ALERTS)
    assert reply.status_code == 422


def test_a_huge_call_is_refused(hub):
    reply = hub().post("/api/alertmanager", content=b" " * (1024 * 1024 + 1), headers=ALERTS)
    assert reply.status_code == 413


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        row(status="unknown"),
        row(labels=None),
        row(startsAt=""),
        row(fingerprint="a\nb"),
        row(fingerprint="f\n"),
    ],
)
def test_a_malformed_alert_does_not_block_the_good_ones(hub, push, bad):
    client = hub()
    client.post("/api/push/subscribe", json=push.subscription(), headers=HUB)
    assert tell(client, bad, row()).status_code == 422
    assert push.told("firing", "MlcNoBot")


def test_an_alert_without_a_worker_says_so(hub, push):
    client = hub()
    client.post("/api/push/subscribe", json=push.subscription(), headers=HUB)
    assert tell(client, row(labels={"alertname": "Watchdog"}, annotations={})).status_code == 200
    assert push.messages[0]["worker"] == "no worker"


def test_a_long_alert_still_fits_one_push(hub, push):
    client = hub()
    client.post("/api/push/subscribe", json=push.subscription(), headers=HUB)
    long = row(
        labels={"alertname": "ą" * 5000, "host": "ą" * 5000}, annotations={"summary": "ą" * 5000}
    )
    assert tell(client, long).status_code == 200
    assert len(json.dumps(push.messages[0])) < 3900


def test_a_service_that_stays_down_makes_alertmanager_try_again(hub, push):
    client = hub()
    client.post("/api/push/subscribe", json=push.subscription(), headers=HUB)
    push.replies.extend([503] * 4)
    assert tell(client, row()).status_code == 503
    assert tell(client, row()).status_code == 200
    assert len(push.messages) == 1


def test_an_unknown_push_service_is_refused(hub, push):
    phone = push.subscription() | {"endpoint": "https://evil.example/x"}
    assert hub().post("/api/push/subscribe", json=phone, headers=HUB).status_code == 422
    assert hub.sender.subscriptions.all() == []


def test_too_many_phones_are_refused(hub, push, monkeypatch):
    monkeypatch.setattr("mlc.hub.subscriptions.MAX_SUBSCRIPTIONS", 1)
    client = hub()
    codes = [
        client.post("/api/push/subscribe", json=push.subscription(n), headers=HUB).status_code
        for n in ("one", "two")
    ]
    assert codes == [201, 409]


def test_a_full_disk_is_reported(hub, push, monkeypatch):
    client = hub()
    client.post("/api/push/subscribe", json=push.subscription(), headers=HUB)

    def broken(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("mlc.hub.subscriptions.os.replace", broken)
    phone = push.subscription("two")
    assert client.post("/api/push/subscribe", json=phone, headers=HUB).status_code == 503
    endpoint = {"endpoint": push.subscription()["endpoint"]}
    assert client.post("/api/push/unsubscribe", json=endpoint, headers=HUB).status_code == 503


def test_a_hub_without_push_settings_has_no_alert_routes(hub):
    client = hub(configured=False)
    assert client.get("/api/push/key", headers=HUB).status_code == 404
    assert tell(client, row()).status_code in (401, 403, 404)
