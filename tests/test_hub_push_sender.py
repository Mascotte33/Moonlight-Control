from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest
from hub_push_kit import alert, make_sender

from mlc.hub.subscription import Subscription
from mlc.observability.fake_push import FakePush


@pytest.fixture
def push():
    fake = FakePush()
    fake.start()
    yield fake
    fake.stop()


def send(sender, *alerts):
    return asyncio.run(sender.send(list(alerts)))


@pytest.mark.parametrize("status", ["firing", "resolved"])
def test_every_phone_gets_the_worker_and_the_alert_name(push, tmp_path, status):
    sender = make_sender(push, tmp_path, "one", "two")
    assert send(sender, alert(status))
    assert sorted(path for path, _ in push.requests) == ["/one", "/two"]
    assert push.messages == 2 * [
        {
            "status": status,
            "alert": "MlcNoBot",
            "worker": "worker-1",
            "summary": "No bot is running",
            "tag": "f1",
        }
    ]


def test_the_request_carries_the_web_push_headers(push, tmp_path):
    sender = make_sender(push, tmp_path, "one")
    assert send(sender, alert())
    headers = {k.lower(): v for k, v in push.requests[0][1].items()}
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["authorization"].startswith("vapid t=")
    assert headers["authorization"].endswith(f"k={sender.key.public}")
    assert headers["ttl"] == "86400"
    assert headers["topic"] == "f1"
    assert headers["urgency"] == "high"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_service_that_is_down_is_tried_again(push, tmp_path, status):
    push.replies.extend([status, status])
    assert send(make_sender(push, tmp_path, "one"), alert())
    assert len(push.requests) == 3
    assert len(push.told("firing", "MlcNoBot")) == 1


def test_the_waits_between_tries_grow(push, tmp_path, monkeypatch):
    waits = []
    real = asyncio.sleep

    async def sleep(delay):
        waits.append(delay)
        await real(0)

    monkeypatch.setattr("mlc.hub.push_sender.asyncio.sleep", sleep)
    push.replies.extend([503] * 4)
    sender = make_sender(push, tmp_path, "one", retry_delays_s=(0.5, 1.0, 2.0))
    assert not send(sender, alert())
    assert [w for w in waits if w] == [0.5, 1.0, 2.0]
    assert len(push.requests) == 4


def test_an_unreachable_service_fails_and_a_later_call_delivers(tmp_path, caplog):
    down = FakePush()
    sender = make_sender(down, tmp_path, "secret-id")
    down._server.server_close()
    assert not send(sender, alert())
    assert "ConnectError" in caplog.text
    assert "secret-id" not in caplog.text
    up = FakePush(down.port)
    up.private = down.private
    up.start()
    try:
        assert send(sender, alert())
        assert up.told("firing", "MlcNoBot")
    finally:
        up.stop()


def test_a_refused_push_is_not_tried_again(push, tmp_path):
    push.replies.append(403)
    assert not send(make_sender(push, tmp_path, "one"), alert())
    assert len(push.requests) == 1


@pytest.mark.parametrize("status", [404, 410])
def test_an_expired_subscription_is_removed_from_the_file(push, tmp_path, status):
    sender = make_sender(push, tmp_path, "one")
    push.replies.append(status)
    assert send(sender, alert())
    assert sender.subscriptions.all() == []
    assert json.loads((tmp_path / "subscriptions.json").read_text()) == []


def test_an_expired_subscription_that_cannot_be_removed_does_not_fail(
    push, tmp_path, monkeypatch, caplog
):
    sender = make_sender(push, tmp_path, "one")
    push.replies.append(410)

    def broken(_endpoint):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sender.subscriptions, "remove", broken)
    assert send(sender, alert())
    assert "No space left on device" in caplog.text


def test_a_repeated_alert_reaches_only_the_phone_that_missed_it(push, tmp_path):
    sender = make_sender(push, tmp_path, "one", retry_delays_s=())
    assert send(sender, alert())
    sender.subscriptions.add(Subscription.model_validate(push.subscription("two")))
    assert send(sender, alert())
    assert [path for path, _ in push.requests] == ["/one", "/two"]
    assert send(sender, alert("resolved"))
    assert send(sender, alert(startsAt="2026-12-28T11:00:00Z"))
    assert len(push.requests) == 6


def test_an_old_delivery_is_forgotten_so_reminders_arrive(push, tmp_path, monkeypatch):
    sender = make_sender(push, tmp_path, "one")
    assert send(sender, alert())
    later = time.monotonic() + 3601
    monkeypatch.setattr("mlc.hub.push_sender.time.monotonic", lambda: later)
    assert send(sender, alert())
    assert len(push.requests) == 2


def test_the_last_phone_failing_makes_the_call_fail(push, tmp_path, monkeypatch):
    sender = make_sender(push, tmp_path, "one", "two", "three")
    real = sender._attempt

    async def attempt(client, receiver, message):
        if receiver.endpoint.endswith("/three"):
            raise RuntimeError("boom")
        return await real(client, receiver, message)

    monkeypatch.setattr(sender, "_attempt", attempt)
    assert not send(sender, alert())
    assert len(push.messages) == 2


def test_a_hanging_service_stops_at_the_deadline(push, tmp_path, monkeypatch):
    sender = make_sender(push, tmp_path, "one", "two", deadline_s=0.3)
    real = sender._attempt

    async def attempt(client, receiver, message):
        if receiver.endpoint.endswith("/two"):
            await asyncio.Event().wait()
        return await real(client, receiver, message)

    monkeypatch.setattr(sender, "_attempt", attempt)
    started = time.monotonic()
    assert not send(sender, alert())
    assert time.monotonic() - started < 3
    assert len(push.messages) == 1


def test_without_a_phone_the_alert_is_not_called_delivered(push, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    sender = make_sender(push, tmp_path)
    assert not send(sender, alert())
    assert "no phone is subscribed" in caplog.text
    assert send(sender)
