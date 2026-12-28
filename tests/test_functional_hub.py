import asyncio
import json
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from hub_fake_agent import fake_agent
from test_agent_end_to_end import free_port, process, script, wait_for
from test_hub_end_to_end import hub_env, statuses

from mlc.hub.app import create_app
from mlc.hub.poll import FleetPoller
from mlc.hub.targets import Worker, load_workers

AGENT_TOKEN = secrets.token_hex(32)
HUB_TOKEN = secrets.token_hex(32)
AUTH = {"Authorization": f"Bearer {HUB_TOKEN}"}


def state_body(ts="1", bot_state='"hunting"'):
    bot = f'{{"state": {bot_state}, "live_mode": false}}'
    return f'{{"status": "ok", "snapshot": {{"ts": {ts}, "bot": {bot}}}}}'.encode()


def fleet_reply(urls, timeout_s=1.0):
    workers = [Worker(f"w{i}", url) for i, url in enumerate(urls)]
    app = create_app(FleetPoller(workers, AGENT_TOKEN, timeout_s), hub_token=HUB_TOKEN)
    return TestClient(app, raise_server_exceptions=False).get("/api/fleet", headers=AUTH)


@contextmanager
def raw_agent(respond):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            respond(self)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "raw",
    [
        state_body(ts="NaN"),
        state_body(ts="Infinity"),
        b"\xff\xfe",
        b"",
        state_body(ts="1" + "0" * 400),
        state_body(bot_state='"\\ud800"'),
        b"[" * 200_000,
    ],
    ids=["nan", "inf", "bad-utf8", "empty", "huge-int", "lone-surrogate", "deep-nesting"],
)
def test_one_malformed_agent_reply_does_not_hide_the_other_worker(raw):
    with fake_agent(raw=raw) as (bad, _), fake_agent() as (good, _):
        reply = fleet_reply([good, bad])
    assert reply.status_code == 200, reply.text
    rows = {row["name"]: row for row in reply.json()["workers"]}
    assert rows["w0"]["status"] == "ok"
    assert set(rows) == {"w0", "w1"}


@pytest.mark.parametrize("port", ["²", "9" * 5000], ids=["superscript", "5000-digits"])
def test_bad_port_does_not_hide_the_other_workers(tmp_path, port):
    path = tmp_path / "agents.json"
    groups = [
        {"targets": ["127.0.0.1:1"], "labels": {"worker": "good"}},
        {"targets": [f"127.0.0.1:{port}"], "labels": {"worker": "bad"}},
    ]
    path.write_text(json.dumps(groups))
    assert load_workers(path) == [Worker("good", "http://127.0.0.1:1")]


def test_redirect_does_not_receive_the_agent_token():
    with fake_agent() as (other, seen):

        def redirect(handler):
            handler.send_response(302)
            handler.send_header("Location", f"{other}{handler.path}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        with raw_agent(redirect) as (url, first):
            row = fleet_reply([url]).json()["workers"][0]
    assert first == [f"Bearer {AGENT_TOKEN}"] * 2
    assert row["status"] == "unreachable"
    assert "302" in row["error"]
    assert seen == []


def test_trickling_body_is_stale_within_the_total_timeout():
    def trickle(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "1000")
        handler.end_headers()
        try:
            for _ in range(50):
                handler.wfile.write(b" ")
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            return

    with raw_agent(trickle) as (slow, _), fake_agent() as (good, _):
        started = time.monotonic()
        rows = fleet_reply([good, slow], timeout_s=0.5).json()["workers"]
        took = time.monotonic() - started
    assert [row["status"] for row in rows] == ["ok", "stale"]
    assert took < 2


def test_twenty_workers_with_nineteen_hung_answer_in_one_timeout():
    with fake_agent(delay_s=5) as (slow, _), fake_agent() as (good, _):
        started = time.monotonic()
        rows = fleet_reply([slow] * 19 + [good]).json()["workers"]
        took = time.monotonic() - started
    assert [row["status"] for row in rows] == ["stale"] * 19 + ["ok"]
    assert took < 3


def test_worker_recovers_while_the_first_readers_are_still_hung():
    release = threading.Event()
    calls = []

    def hang_first_poll(handler):
        calls.append(handler.path)
        if len(calls) <= 2:
            release.wait(30)
        payload = b'{"agent": "ok", "bot": "ok"}' if handler.path == "/health" else state_body()
        try:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
        except OSError:
            return

    with raw_agent(hang_first_poll) as (url, _):
        poller = FleetPoller([Worker("w", url)], AGENT_TOKEN, 0.5)
        try:
            assert asyncio.run(poller.fleet())[0]["status"] == "stale"
            assert not release.is_set()
            assert asyncio.run(poller.fleet())[0]["status"] == "ok"
        finally:
            release.set()
    assert len(calls) == 4


def test_running_hub_listens_on_loopback_only(ipc_root):
    port = free_port()
    token_file = ipc_root / "hub.token"
    token_file.write_text(HUB_TOKEN)
    targets = ipc_root / "agents.json"
    targets.write_text("[]")
    env = hub_env(ipc_root, port, AGENT_TOKEN, targets, token_file)
    del env["MLC_HUB_BIND"]

    def listening():
        found = set()
        for table in ("/proc/net/tcp", "/proc/net/tcp6"):
            path = Path(table)
            if not path.exists():
                continue
            for line in path.read_text().splitlines()[1:]:
                fields = line.split()
                address, _, local_port = fields[1].rpartition(":")
                if fields[3] == "0A" and int(local_port, 16) == port:
                    found.add(address)
        return found

    with process([script("mlc-hub")], env, ipc_root / "hub.out"):
        assert wait_for("hub listening", listening) == {
            f"{int.from_bytes(socket.inet_aton('127.0.0.1'), 'little'):08X}"
        }
        reply = httpx.get(f"http://127.0.0.1:{port}/api/fleet", headers=AUTH, trust_env=False)
    assert reply.json() == {"workers": []}
    out = (ipc_root / "hub.out").read_text()
    assert HUB_TOKEN not in out
    assert AGENT_TOKEN not in out


@pytest.mark.parametrize(
    "health",
    [
        b'{"agent": "\\ud800", "bot": "ok"}',
        b'{"agent": {"a": 1}, "bot": "ok"}',
        b'{"agent": "ok", "bot": ' + b"1" * 5000 + b"}",
        b"[" * 200_000,
    ],
    ids=["lone-surrogate", "nested", "huge-int", "deep-nesting"],
)
def test_worker_with_a_malformed_health_reply_recovers_and_keeps_its_last_ok_age(health):
    broken = threading.Event()

    def respond(handler):
        good = b'{"agent": "ok", "bot": "ok", "extra": "\\ud800"}'
        payload = state_body()
        if handler.path == "/health":
            payload = health if broken.is_set() else good
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    with raw_agent(respond) as (url, _), fake_agent() as (good, _):
        workers = [Worker("good", good), Worker("odd", url)]
        app = create_app(FleetPoller(workers, AGENT_TOKEN, 1.0), hub_token=HUB_TOKEN)
        client = TestClient(app, raise_server_exceptions=False)

        def poll():
            reply = client.get("/api/fleet", headers=AUTH)
            assert reply.status_code == 200, reply.text
            good_row, odd_row = reply.json()["workers"]
            assert good_row["status"] == "ok"
            return odd_row

        first = poll()
        assert (first["status"], first["health"]) == ("ok", {"agent": "ok", "bot": "ok"})
        broken.set()
        row = poll()
        assert row["status"] == "unreachable"
        assert row["error"]
        empty = ("health", "bot_status", "bot_state", "live_mode", "state_age_s")
        assert [row[key] for key in empty] == [None] * 5
        assert row["last_ok_age_s"] >= 0
        broken.clear()
        assert poll()["status"] == "ok"


def test_running_hub_survives_bad_targets_and_a_malformed_last_worker(ipc_root):
    port = free_port()
    token_file = ipc_root / "hub.token"
    token_file.write_text(HUB_TOKEN)
    targets = ipc_root / "agents.json"
    with fake_agent() as (good, _), fake_agent(raw=b"[" * 200_000) as (bad, _):
        addresses = {
            "good": good.removeprefix("http://"),
            "public": "8.8.8.8:80",
            "superscript": "127.0.0.1:\u00b2",
            "bad": bad.removeprefix("http://"),
        }
        targets.write_text(
            json.dumps([{"targets": [t], "labels": {"worker": n}} for n, t in addresses.items()])
        )
        env = hub_env(ipc_root, port, AGENT_TOKEN, targets, token_file)
        with (
            process([script("mlc-hub")], env, ipc_root / "hub.out"),
            httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client,
        ):
            statuses(client, AUTH, {"good": "ok", "bad": "unreachable"})
            agent_auth = {"Authorization": f"Bearer {AGENT_TOKEN}"}
            assert client.get("/api/fleet", headers=agent_auth).status_code == 401
    out = (ipc_root / "hub.out").read_text()
    assert "group 1 skipped" in out
    assert "group 2 skipped" in out
    assert AGENT_TOKEN not in out


@pytest.mark.parametrize(
    ("host", "accepted"),
    [
        ("100.64.0.0", True),
        ("100.127.255.255", True),
        ("100.63.255.255", False),
        ("100.128.0.0", False),
        ("0.0.0.0", False),  # noqa: S104 refused input
        ("127.0.0.2", False),
        ("localhost", False),
        ("[fd7a:115c:a1e0::1]", False),
        ("127.0.0.1\n", False),
    ],
)
def test_agent_token_only_goes_to_loopback_or_tailscale_targets(tmp_path, host, accepted):
    path = tmp_path / "agents.json"
    path.write_text(json.dumps([{"targets": [f"{host}:8787"], "labels": {"worker": "w"}}]))
    assert load_workers(path) == ([Worker("w", f"http://{host}:8787")] if accepted else [])


def test_default_targets_file_is_found_from_another_directory(ipc_root, monkeypatch):
    port = free_port()
    token_file = ipc_root / "hub.token"
    token_file.write_text(HUB_TOKEN)
    env = hub_env(ipc_root, port, AGENT_TOKEN, "", token_file)
    del env["MLC_HUB_TARGETS"]
    monkeypatch.chdir(ipc_root)

    def answers():
        try:
            return httpx.get(f"http://127.0.0.1:{port}/", headers=AUTH, trust_env=False).status_code
        except httpx.TransportError:
            return None

    with process([script("mlc-hub")], env, ipc_root / "hub.out"):
        assert wait_for("hub answering", answers) == 404
