import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from hub_fake_agent import fake_agent

from mlc.hub import relay, worker_routes
from mlc.hub.app import create_app
from mlc.hub.poll import FleetPoller
from mlc.hub.targets import Worker

HUB_TOKEN = "h" * 32
AGENT_TOKEN = "a" * 32
PNG = b"\x89PNG\r\n\x1a\nrest"
NAME = "bot/a & b@1:2?x=#ż"
READS = ["/api/worker/logs", "/api/worker/screenshot"]


def hub(url, *others):
    workers = [*others, Worker(NAME, url)]
    app = create_app(FleetPoller(workers, AGENT_TOKEN, 1.0), hub_token=HUB_TOKEN)
    return TestClient(app, headers={"Authorization": f"Bearer {HUB_TOKEN}"})


def order(client, cmd="estop", worker=NAME):
    return client.post("/api/worker/command", params={"worker": worker}, json={"cmd": cmd})


def read(client, path, worker=NAME, **params):
    return client.get(path, params={"worker": worker, **params})


@pytest.mark.parametrize("cmd", ["pause", "stop", "estop"])
def test_an_order_reaches_only_the_named_agent_with_the_agent_token(cmd):
    with fake_agent(body={"ok": True}) as (url, seen), fake_agent() as (other, other_seen):
        reply = order(hub(url, Worker("other", other)), cmd)
    assert (reply.status_code, reply.json()) == (200, {"ok": True})
    assert seen == [("POST", "/command", f"Bearer {AGENT_TOKEN}")]
    assert other_seen == []


def test_a_refusal_by_the_bot_is_not_turned_into_success():
    with fake_agent(body={"ok": False, "error": "busy"}) as (url, _):
        assert order(hub(url)).json() == {"ok": False, "error": "busy"}


@pytest.mark.parametrize(
    "body",
    [
        {"cmd": "resume"},
        {"cmd": "reload_config"},
        {"cmd": "get_snapshot"},
        {"cmd": "live_mode"},
        {"cmd": "ESTOP"},
        {"cmd": ["estop"]},
        {"cmd": None},
        {"cmd": "stop", "live_mode": True},
        {},
        [],
    ],
)
def test_orders_outside_the_list_never_reach_the_agent(body):
    with fake_agent(body={"ok": True}) as (url, seen):
        reply = hub(url).post("/api/worker/command", params={"worker": NAME}, json=body)
    assert reply.status_code == 422
    assert seen == []


@pytest.mark.parametrize("name", ["", "missing", "bot", "http://127.0.0.1:1"])
def test_an_unknown_worker_is_404_everywhere(name):
    with fake_agent() as (url, seen):
        client = hub(url)
        replies = [order(client, worker=name), *(read(client, p, worker=name) for p in READS)]
    assert [r.status_code for r in replies] == [404, 404, 404]
    assert seen == []


def test_worker_routes_need_the_hub_token():
    with fake_agent() as (url, seen):
        client = hub(url)
        for token in ("", "Bearer wrong", f"Bearer {AGENT_TOKEN}"):
            client.headers["Authorization"] = token
            replies = [order(client), *(read(client, p) for p in READS)]
            assert [r.status_code for r in replies] == [401, 401, 401]
    assert seen == []


def test_logs_and_screenshot_come_from_the_agent():
    with fake_agent(body={"lines": ["one"], "truncated": False}) as (url, seen):
        logs = read(hub(url), READS[0], lines=5)
    assert logs.json() == {"lines": ["one"], "truncated": False}
    assert seen == [("GET", "/logs?lines=5", f"Bearer {AGENT_TOKEN}")]
    with fake_agent(raw=PNG) as (url, seen):
        shot = read(hub(url), READS[1])
    assert (shot.content, shot.headers["content-type"]) == (PNG, "image/png")
    assert shot.headers["x-content-type-options"] == "nosniff"
    assert shot.headers["cache-control"] == "no-store"
    assert seen == [("GET", "/screenshot", f"Bearer {AGENT_TOKEN}")]


@pytest.mark.parametrize("lines", ["0", "-1", "201", "nan", "inf", "1.5", ""])
def test_bad_line_counts_are_refused(lines):
    with fake_agent() as (url, seen):
        assert read(hub(url), READS[0], lines=lines).status_code == 422
    assert seen == []


@pytest.mark.parametrize("raw", [b"", b"<html>", b"[]", b"{}", b'{"ok": "yes"}', b"[" * 100_000])
def test_malformed_agent_replies_are_502(raw):
    with fake_agent(raw=raw) as (url, _):
        client = hub(url)
        replies = [order(client), *(read(client, p) for p in READS)]
    assert [r.status_code for r in replies] == [502, 502, 502]


@pytest.mark.parametrize(
    ("status", "body", "expected", "detail"),
    [
        (401, {"detail": "unauthorized"}, 502, "refused the token"),
        (403, {}, 502, "refused the token"),
        (302, {}, 502, "answered 302"),
        (504, {"detail": "bot did not answer"}, 504, "bot did not answer"),
        (500, {"detail": ["odd"]}, 500, "answered 500"),
    ],
)
def test_agent_errors_keep_their_reason(status, body, expected, detail):
    with fake_agent(status=status, body=body) as (url, _):
        reply = order(hub(url))
    assert reply.status_code == expected
    assert detail in reply.json()["detail"]


def test_an_oversized_reply_is_cut_off(monkeypatch):
    monkeypatch.setattr(relay, "MAX_REPLY_BYTES", 1000)
    with fake_agent(raw=PNG + b"x" * 1000) as (url, _):
        reply = read(hub(url), READS[1])
    assert (reply.status_code, reply.json()["detail"]) == (502, "the agent reply is too large")


def test_an_unreachable_agent_is_502():
    with fake_agent() as (url, _):
        pass
    client = hub(url)
    replies = [order(client), *(read(client, p) for p in READS)]
    assert [r.status_code for r in replies] == [502, 502, 502]


def test_a_hung_agent_is_504_and_the_order_is_sent_once(monkeypatch):
    monkeypatch.setattr(worker_routes, "COMMAND_TIMEOUT_S", 0.3)
    with fake_agent(delay_s=1.5, body={"ok": True}) as (url, seen):
        started = time.monotonic()
        reply = order(hub(url))
        assert time.monotonic() - started < 1.2
    assert reply.status_code == 504
    assert len(seen) == 1


def test_estop_passes_while_other_calls_hang():
    with (
        fake_agent(delay_s=3, raw=PNG) as (slow, slow_seen),
        fake_agent(body={"ok": True}) as (url, _),
        hub(url, Worker("slow", slow)) as client,
        ThreadPoolExecutor(12) as pool,
    ):
        hung = [pool.submit(read, client, READS[1], "slow") for _ in range(12)]
        deadline = time.monotonic() + 2
        while len(slow_seen) < 12 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(slow_seen) == 12
        started = time.monotonic()
        assert order(client).json() == {"ok": True}
        assert time.monotonic() - started < 1
        assert not any(call.done() for call in hung)


def test_hub_limits_are_shorter_than_the_limits_in_the_browser():
    assert worker_routes.COMMAND_TIMEOUT_S < 5
    assert worker_routes.LOGS_TIMEOUT_S < 5
    assert worker_routes.SCREENSHOT_TIMEOUT_S < 15
