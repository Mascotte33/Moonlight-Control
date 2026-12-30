from __future__ import annotations

import asyncio
import json
import logging
import secrets
from contextlib import ExitStack

import httpx
import pytest
from hub_fake_agent import fake_agent
from own_port import closed_port
from test_agent_end_to_end import wait_for
from test_hub_end_to_end import start_hub, statuses

from mlc.hub.poll import FleetPoller
from mlc.hub.targets import Worker

TRACEBACK = "Traceback (most recent call last)"
TOO_DEEP = b"[" * 200_000


def poll(urls, token, timeout_s=1.0):
    workers = [Worker(f"w{i}", url) for i, url in enumerate(urls)]
    rows = asyncio.run(FleetPoller(workers, token, timeout_s).fleet())
    return {row["name"]: row for row in rows}


def test_the_real_hub_logs_the_cause_for_the_last_worker_and_no_token(ipc_root):
    agent_token = secrets.token_hex(32)
    hub_token = secrets.token_hex(32)
    token_file = ipc_root / "hub.token"
    token_file.write_text(hub_token)
    targets = ipc_root / "agents.json"
    log = ipc_root / "hub.out"
    with ExitStack() as stack:
        good, _ = stack.enter_context(fake_agent())
        bad, _ = stack.enter_context(fake_agent(raw=TOO_DEEP))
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
        fleet = statuses(client, auth, {"good": "ok", "bad": "unreachable"})
        assert fleet["bad"]["error"] == "RecursionError"
        assert fleet["bad"]["live_mode"] is None
        assert TRACEBACK not in json.dumps(fleet)
        text = wait_for(
            "traceback in the hub log",
            lambda: log.read_text() if "\nRecursionError: " in log.read_text() else None,
        )
        assert hub.poll() is None
        statuses(client, auth, {"good": "ok", "bad": "unreachable"})
    assert "worker bad: poll failed with RecursionError" in text
    assert TRACEBACK in text
    assert "in fetch" in text
    assert "reply.json()" in text
    assert "worker good" not in text
    assert agent_token not in log.read_text()
    assert hub_token not in log.read_text()


def test_error_raised_while_sending_the_token_does_not_log_it(monkeypatch, caplog):
    token = secrets.token_hex(32)
    sent = []

    async def send(self, request, **kwargs):
        sent.append(request.headers["Authorization"])
        raise RuntimeError("transport broke")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    rows = poll(["http://127.0.0.1:1"], token)
    assert rows["w0"]["error"] == "RuntimeError"
    assert f"Bearer {token}" in sent
    assert "RuntimeError: transport broke" in caplog.text
    assert "client.get(" in caplog.text
    assert token not in caplog.text


@pytest.mark.parametrize("kind", ["stale", "refused", "bad_reply"])
def test_expected_failures_do_not_log_a_traceback(kind, caplog):
    caplog.set_level(logging.WARNING)
    with ExitStack() as stack:
        if kind == "refused":
            url = f"http://127.0.0.1:{stack.enter_context(closed_port())}"
        else:
            options = {"stale": {"delay_s": 2}, "bad_reply": {"raw": b"not json"}}[kind]
            url, _ = stack.enter_context(fake_agent(**options))
        rows = poll([url], "a" * 32, timeout_s=0.3)
    assert rows["w0"]["status"] == ("stale" if kind == "stale" else "unreachable")
    assert "poll failed with" not in caplog.text
    assert TRACEBACK not in caplog.text
