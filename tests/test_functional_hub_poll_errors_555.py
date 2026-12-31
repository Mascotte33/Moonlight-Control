from __future__ import annotations

import asyncio
import json
import re
import secrets
from contextlib import ExitStack
from urllib.parse import quote

import httpx
import pytest
from hub_fake_agent import fake_agent
from own_port import closed_port
from test_functional_hub import raw_agent
from test_hub_end_to_end import start_hub, statuses

from mlc.hub.poll import FleetPoller
from mlc.hub.poll_errors import PollErrorLog
from mlc.hub.targets import Worker

TRACEBACK = "Traceback (most recent call last)"
TOO_DEEP = b"[" * 200_000
TOKEN = "a:b/c+d=" + "e" * 32


def polls(poller, times=1):
    for _ in range(times):
        rows = asyncio.run(poller.fleet())
    return [row["status"] for row in rows]


def upper_hex(token):
    return quote(token, safe="")


def lower_hex(token):
    return re.sub("%[0-9A-F]{2}", lambda m: m[0].lower(), upper_hex(token))


@pytest.mark.parametrize("form", [str, upper_hex, lower_hex], ids=["plain", "%3A", "%3a"])
@pytest.mark.parametrize("chained", [False, True], ids=["direct", "cause"])
def test_the_agent_token_is_masked_in_every_encoded_form(monkeypatch, caplog, form, chained):
    leaked = form(TOKEN)

    async def send(self, request, **kwargs):
        if chained:
            raise RuntimeError("outer") from ValueError(f"cannot send {leaked}")
        raise RuntimeError(f"cannot send {leaked}")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    poller = FleetPoller([Worker("w0", "http://127.0.0.1:1")], TOKEN)
    assert polls(poller) == ["unreachable"]
    assert "Error: cannot send " in caplog.text
    assert leaked not in caplog.text
    assert "Error: cannot send [agent token]" in caplog.text


def mixed_hex(token):
    turns = iter(range(len(token)))
    return re.sub(
        "%[0-9A-F]{2}",
        lambda m: m[0].lower() if next(turns) % 2 else m[0],
        upper_hex(token),
    )


@pytest.mark.parametrize(
    "token",
    [
        "(x|y)[z]*.+?^$" + "e" * 32,
        "a\\d{2}\\1/:" + "e" * 32,
        "a%2Fb%zz%/:" + "e" * 32,
        'it\'s/"q":' + "e" * 32,
    ],
    ids=["metacharacters", "backslashes", "literal-percent", "quotes"],
)
@pytest.mark.parametrize("form", [str, repr, upper_hex, lower_hex, mixed_hex])
def test_a_token_with_special_characters_is_masked_everywhere_in_the_text(caplog, token, form):
    leaked = form(token)
    PollErrorLog(token).failed("w0", RuntimeError(f"<{leaked}> and <{leaked}>"))
    masked = "'[agent token]'" if form is repr else "[agent token]"
    assert leaked not in caplog.text
    assert f"RuntimeError: <{masked}> and <{masked}>" in caplog.text.replace('"', "'")


def test_only_the_percent_escapes_ignore_case(caplog):
    other = upper_hex(TOKEN).replace("e" * 32, "E" * 32)
    PollErrorLog(TOKEN).failed("w0", RuntimeError(f"cannot send {other}"))
    assert f"RuntimeError: cannot send {other}" in caplog.text


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_never_carries_the_agent_token_to_another_host(status, caplog):
    with fake_agent() as (other, seen):

        def redirect(handler):
            handler.send_response(status)
            handler.send_header("Location", f"{other}{handler.path}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        with raw_agent(redirect) as (url, first):
            assert polls(FleetPoller([Worker("w0", url)], TOKEN)) == ["unreachable"]
    assert first == [f"Bearer {TOKEN}"] * 2
    assert seen == []
    assert TOKEN not in caplog.text


def test_an_expected_failure_between_two_equal_ones_does_not_log_again(caplog):
    with ExitStack() as stack:
        url, _ = stack.enter_context(fake_agent(raw=TOO_DEEP))
        port = stack.enter_context(closed_port())
        poller = FleetPoller([Worker("w0", url)], TOKEN)
        assert polls(poller, 2) == ["unreachable"]
        poller.workers = [Worker("w0", f"http://127.0.0.1:{port}")]
        assert polls(poller) == ["unreachable"]
        poller.workers = [Worker("w0", url)]
        assert polls(poller, 2) == ["unreachable"]
    assert caplog.text.count("worker w0: poll failed with RecursionError") == 1


def test_the_last_worker_failing_later_is_still_logged_and_recovery_is_per_worker(caplog):
    with ExitStack() as stack:
        good, _ = stack.enter_context(fake_agent())
        bad, _ = stack.enter_context(fake_agent(raw=TOO_DEEP))
        poller = FleetPoller([Worker("w0", bad), Worker("w1", good)], TOKEN)
        assert polls(poller, 3) == ["unreachable", "ok"]
        assert "worker w1" not in caplog.text
        poller.workers = [Worker("w0", bad), Worker("w1", bad)]
        assert polls(poller, 3) == ["unreachable", "unreachable"]
    assert caplog.text.count("worker w0: poll failed with RecursionError") == 1
    assert caplog.text.count("worker w1: poll failed with RecursionError") == 1


def test_the_real_hub_logs_a_repeating_failure_once(ipc_root):
    agent_token = secrets.token_hex(32)
    hub_token = secrets.token_hex(32)
    token_file = ipc_root / "hub.token"
    token_file.write_text(hub_token)
    targets = ipc_root / "agents.json"
    log = ipc_root / "hub.out"
    with ExitStack() as stack:
        good, _ = stack.enter_context(fake_agent())
        bad, seen = stack.enter_context(fake_agent(raw=TOO_DEEP))
        groups = [
            {"targets": [url.removeprefix("http://")], "labels": {"worker": name}}
            for name, url in (("good", good), ("bad", bad))
        ]
        targets.write_text(json.dumps(groups))
        hub, port = start_hub(stack, ipc_root, agent_token, targets, token_file)
        client = stack.enter_context(
            httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False)
        )
        auth = {"Authorization": f"Bearer {hub_token}"}
        for _ in range(10):
            fleet = statuses(client, auth, {"good": "ok", "bad": "unreachable"})
            assert fleet["bad"]["error"] == "RecursionError"
            assert fleet["bad"]["live_mode"] is None
        assert hub.poll() is None
        assert len(seen) >= 20
    text = log.read_text()
    assert text.count("worker bad: poll failed with RecursionError") == 1
    assert text.count(TRACEBACK) == 1
    assert agent_token not in text
    assert hub_token not in text
