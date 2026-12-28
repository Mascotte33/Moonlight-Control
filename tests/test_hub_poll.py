import asyncio
import socket
import time

import pytest
from hub_fake_agent import fake_agent

from mlc.hub.poll import FleetPoller, agent_timeout
from mlc.hub.targets import Worker

AGENT_TOKEN = "a" * 32


def dead_url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"


def fleet(urls, timeout_s=1.0):
    workers = [Worker(f"w{i}", url) for i, url in enumerate(urls)]
    poller = FleetPoller(workers, AGENT_TOKEN, timeout_s)
    return {row["name"]: row for row in asyncio.run(poller.fleet())}, poller


def test_healthy_agent_reports_health_state_and_live_mode():
    with fake_agent() as (url, _):
        rows, _ = fleet([url])
    row = rows["w0"]
    assert row["status"] == "ok"
    assert row["error"] is None
    assert row["health"] == {"agent": "ok", "bot": "ok"}
    assert (row["bot_status"], row["bot_state"], row["live_mode"]) == ("ok", "hunting", False)
    assert 0 <= row["state_age_s"] < 5
    assert 0 <= row["last_ok_age_s"] < 1


def test_hub_only_reads_health_and_state_with_the_agent_token():
    with fake_agent() as (url, seen):
        fleet([url])
    assert sorted(seen) == [
        ("GET", "/health", f"Bearer {AGENT_TOKEN}"),
        ("GET", "/state", f"Bearer {AGENT_TOKEN}"),
    ]


def test_slow_agent_is_stale_and_does_not_block_the_last_worker():
    with fake_agent(delay_s=5) as (slow, _), fake_agent() as (good, _):
        started = time.monotonic()
        rows, _ = fleet([slow, dead_url(), good], timeout_s=0.5)
        took = time.monotonic() - started
    assert took < 2
    assert rows["w0"]["status"] == "stale"
    assert rows["w0"]["live_mode"] is None
    assert rows["w1"]["status"] == "unreachable"
    assert rows["w2"]["status"] == "ok"


def test_stale_keeps_the_age_of_the_last_good_poll():
    with fake_agent() as (url, _):
        workers = [Worker("w", url)]
        poller = FleetPoller(workers, AGENT_TOKEN, 0.3)
        assert asyncio.run(poller.fleet())[0]["status"] == "ok"
    poller.last_ok["w"] -= 10
    with fake_agent(delay_s=3) as (slow, _):
        poller.workers = [Worker("w", slow)]
        row = asyncio.run(poller.fleet())[0]
    assert row["status"] == "stale"
    assert row["last_ok_age_s"] >= 10
    assert row["bot_state"] is None


def test_never_seen_worker_has_no_last_ok_age():
    rows, _ = fleet([dead_url()])
    assert rows["w0"]["status"] == "unreachable"
    assert rows["w0"]["last_ok_age_s"] is None


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 401, "body": {"detail": "unauthorized"}}, "answered 401"),
        ({"raw": b"not json"}, "is not JSON"),
        ({"body": ["a", "list"]}, "not a JSON object"),
    ],
)
def test_bad_agent_reply_is_unreachable(kwargs, error):
    with fake_agent(**kwargs) as (url, _):
        rows, _ = fleet([url])
    assert rows["w0"]["status"] == "unreachable"
    assert error in rows["w0"]["error"]


@pytest.mark.parametrize(
    "body",
    [{"status": "no_bot", "snapshot": None}, {"status": "ok", "snapshot": {"ts": True, "bot": 3}}],
)
def test_odd_state_shapes_report_nulls(body):
    with fake_agent(body=body) as (url, _):
        rows, _ = fleet([url])
    row = rows["w0"]
    assert row["status"] == "ok"
    assert (row["bot_state"], row["live_mode"], row["state_age_s"]) == (None, None, None)


def test_malformed_url_does_not_hide_the_last_worker():
    with fake_agent() as (good, _):
        rows, _ = fleet(["http://bad host:1", "http://[::1:1", good])
    assert rows["w0"]["status"] == "unreachable"
    assert rows["w1"]["status"] == "unreachable"
    assert rows["w2"]["status"] == "ok"


def test_empty_fleet():
    rows, _ = fleet([])
    assert rows == {}


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "0", "-1", "31", "x", ""])
def test_bad_agent_timeouts_are_refused(value):
    with pytest.raises(ValueError, match="MLC_HUB_AGENT_TIMEOUT"):
        agent_timeout(value)


def test_agent_timeout_accepts_a_positive_number():
    assert agent_timeout("2.5") == 2.5
