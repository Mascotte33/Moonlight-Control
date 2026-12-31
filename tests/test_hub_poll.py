import asyncio
import time
from contextlib import contextmanager
from urllib.parse import quote

import httpx
import pytest
from hub_fake_agent import fake_agent
from own_port import closed_port

from mlc.hub.poll import FleetPoller, agent_timeout
from mlc.hub.targets import Worker

AGENT_TOKEN = "a" * 32


@contextmanager
def dead_url():
    with closed_port() as port:
        yield f"http://127.0.0.1:{port}"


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
        with dead_url() as dead:
            rows, _ = fleet([slow, dead, good], timeout_s=0.5)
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
    with dead_url() as url:
        rows, _ = fleet([url])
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


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"status": ["ok"]}, "invalid bot status"),
        ({"status": "ok", "snapshot": {"bot": {"state": {"a": 1}}}}, "invalid bot state"),
        ({"status": "ok", "snapshot": {"bot": {"state": "\ud800"}}}, "invalid bot state"),
        ({"status": "ok", "snapshot": {"bot": {"live_mode": "false"}}}, "invalid live_mode"),
        ({"status": "ok", "snapshot": {"ts": 10**400}}, "invalid ts"),
        ({"status": "ok", "snapshot": {"ts": float("nan")}}, "invalid ts"),
    ],
)
def test_wrong_kind_of_value_is_unreachable_and_hides_nobody(body, error):
    with fake_agent(body=body) as (bad, _), fake_agent() as (good, _):
        rows, _ = fleet([bad, good])
    assert rows["w0"]["status"] == "unreachable"
    assert error in rows["w0"]["error"]
    assert rows["w0"]["live_mode"] is None
    assert rows["w1"]["status"] == "ok"


def test_unexpected_error_is_logged_and_hides_nobody(monkeypatch, caplog):
    real = FleetPoller.read

    async def read(self, client, worker):
        if worker.name == "w0":
            raise RuntimeError("boom")
        return await real(self, client, worker)

    monkeypatch.setattr(FleetPoller, "read", read)
    with fake_agent() as (good, _):
        rows, _ = fleet([good, good])
    assert (rows["w0"]["status"], rows["w0"]["error"]) == ("unreachable", "RuntimeError")
    assert rows["w1"]["status"] == "ok"
    assert "worker w0: poll failed with RuntimeError" in caplog.text
    assert "Traceback (most recent call last)" in caplog.text
    assert 'raise RuntimeError("boom")' in caplog.text


@pytest.mark.parametrize("token", [AGENT_TOKEN, "a/b+c%'\\" + "d" * 32])
@pytest.mark.parametrize(
    "form",
    [
        str,
        repr,
        lambda header: quote(header, safe=""),
        lambda header: quote(header, safe="").replace("%2F", "%2f").replace("%5C", "%5c"),
    ],
    ids=["plain", "repr", "percent", "percent-mixed-case"],
)
def test_error_text_that_holds_the_agent_token_is_logged_without_it(
    monkeypatch, caplog, token, form
):
    raised = []

    async def send(self, request, **kwargs):
        raised.append(form(request.headers["Authorization"]))
        raise RuntimeError(f"cannot send {raised[-1]}")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    poller = FleetPoller([Worker("w0", "http://127.0.0.1:1")], token)
    row = asyncio.run(poller.fleet())[0]
    assert row["error"] == "RuntimeError"
    assert any(token[-32:] in text for text in raised)
    assert "RuntimeError: cannot send " in caplog.text
    assert "[agent token]" in caplog.text
    assert token[-32:] not in caplog.text


def failing_reads(monkeypatch, failures):
    real = FleetPoller.read

    async def read(self, client, worker):
        failure = failures.get(worker.name)
        if failure == "type":
            raise TypeError("bad kind")
        if failure == "place":
            raise RuntimeError("another place")
        if failure:
            raise RuntimeError(f"boom {time.monotonic_ns()}")
        return await real(self, client, worker)

    monkeypatch.setattr(FleetPoller, "read", read)


def polls(poller, times=1):
    for _ in range(times):
        rows = asyncio.run(poller.fleet())
    return [row["status"] for row in rows]


def test_repeating_failure_is_logged_once_per_worker(monkeypatch, caplog):
    failing_reads(monkeypatch, {"w1": "boom", "w2": "boom"})
    with fake_agent() as (url, _):
        poller = FleetPoller([Worker(f"w{i}", url) for i in range(3)], AGENT_TOKEN)
        assert polls(poller, 5) == ["ok", "unreachable", "unreachable"]
    assert caplog.text.count("worker w1: poll failed with RuntimeError") == 1
    assert caplog.text.count("worker w2: poll failed with RuntimeError") == 1
    assert caplog.text.count("Traceback (most recent call last)") == 2


def test_a_different_failure_is_logged_and_alternating_ones_do_not_repeat(monkeypatch, caplog):
    failures = {}
    failing_reads(monkeypatch, failures)
    poller = FleetPoller([Worker("w0", "http://127.0.0.1:1")], AGENT_TOKEN)
    for failure in ("boom", "type", "place", "boom", "type", "place"):
        failures["w0"] = failure
        assert polls(poller) == ["unreachable"]
    assert caplog.text.count("Traceback (most recent call last)") == 3
    assert caplog.text.count("RuntimeError: boom") == 1
    assert caplog.text.count("TypeError: bad kind") == 1
    assert caplog.text.count("RuntimeError: another place") == 1


def test_the_same_failure_after_a_good_poll_is_logged_again(monkeypatch, caplog):
    failures = {"w0": "boom"}
    failing_reads(monkeypatch, failures)
    with fake_agent() as (url, _):
        poller = FleetPoller([Worker("w0", url)], AGENT_TOKEN)
        assert polls(poller, 2) == ["unreachable"]
        failures.clear()
        assert polls(poller) == ["ok"]
        failures["w0"] = "boom"
        assert polls(poller, 2) == ["unreachable"]
    assert caplog.text.count("worker w0: poll failed with RuntimeError") == 2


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


def test_a_real_agent_reply_that_keeps_breaking_the_hub_is_logged_once(caplog):
    with fake_agent(raw=b"[" * 200_000) as (url, seen):
        poller = FleetPoller([Worker("w0", url)], AGENT_TOKEN)
        assert polls(poller, 4) == ["unreachable"]
    assert len(seen) == 8
    assert caplog.text.count("worker w0: poll failed with RecursionError") == 1
