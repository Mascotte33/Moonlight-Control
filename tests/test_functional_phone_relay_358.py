import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from hub_fake_agent import fake_agent

from mlc.hub.app import create_app
from mlc.hub.poll import FleetPoller
from mlc.hub.targets import Worker

HUB_TOKEN = "h" * 32
AGENT_TOKEN = "agent:token/with+signs=" + "a" * 16
ENCODED = quote(AGENT_TOKEN, safe="")
FORMS = (AGENT_TOKEN, ENCODED, ENCODED.replace("%3A", "%3a").replace("%2F", "%2f"))
READS = ("/api/worker/logs", "/api/worker/screenshot")


@contextmanager
def agent(respond):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            seen.append((self.command, self.path, self.rfile.read(length)))
            respond(self)

        do_GET = do_POST = answer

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


def send(handler, status, payload=b"", **headers):
    handler.send_response(status)
    for name, value in {"Content-Length": str(len(payload)), **headers}.items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(payload)


def hub(*urls):
    workers = [Worker(f"w{i}", url) for i, url in enumerate(urls)]
    app = create_app(FleetPoller(workers, AGENT_TOKEN, 1.0), hub_token=HUB_TOKEN)
    return TestClient(app, headers={"Authorization": f"Bearer {HUB_TOKEN}"})


def estop(client, worker="w0"):
    return client.post("/api/worker/command", params={"worker": worker}, json={"cmd": "estop"})


def replies(client):
    return [estop(client), *(client.get(path, params={"worker": "w0"}) for path in READS)]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_never_carries_the_agent_token_or_the_order_to_another_host(status):
    with (
        fake_agent(body={"ok": True}) as (other, other_seen),
        agent(lambda h: send(h, status, Location=other + "/command")) as (url, seen),
    ):
        assert [r.status_code for r in replies(hub(url))] == [502, 502, 502]
    assert len(seen) == 3
    assert other_seen == []


@pytest.mark.parametrize("status", [None, 200, 302, 401, 403, 500])
def test_hub_errors_and_logs_never_hold_the_agent_token(status, caplog):
    caplog.set_level(logging.DEBUG)
    with agent(lambda h: send(h, status or 200, b"<bad>")) as (url, _):
        if status:
            texts = [r.text + str(r.headers) for r in replies(hub(url))]
    if not status:
        texts = [r.text + str(r.headers) for r in replies(hub(url))]
    for form in FORMS:
        assert not any(form in text for text in [*texts, caplog.text])


def test_only_the_order_reaches_the_agent_command_api():
    with agent(lambda h: send(h, 200, b'{"ok": true}')) as (url, seen):
        assert estop(hub(url)).json() == {"ok": True}
    [(method, path, body)] = seen
    assert (method, path, json.loads(body)) == ("POST", "/command", {"cmd": "estop"})


def test_estop_passes_while_every_other_call_to_the_same_agent_hangs():
    release = threading.Event()

    def respond(handler):
        if handler.command == "POST":
            send(handler, 200, b'{"ok": true}')
        else:
            release.wait(20)

    with agent(respond) as (url, seen), hub(url) as client, ThreadPoolExecutor(45) as pool:
        hung = [pool.submit(client.get, READS[1], params={"worker": "w0"}) for _ in range(45)]
        try:
            deadline = time.monotonic() + 8
            while len(seen) < 45 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert len(seen) == 45
            started = time.monotonic()
            assert estop(client).json() == {"ok": True}
            assert time.monotonic() - started < 2
            assert not any(call.done() for call in hung)
        finally:
            release.set()


def test_an_agent_that_drips_its_reply_still_hits_the_command_deadline(monkeypatch):
    monkeypatch.setattr("mlc.hub.worker_routes.COMMAND_TIMEOUT_S", 0.5)

    def drip(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "1000")
        handler.end_headers()
        try:
            for _ in range(30):
                handler.wfile.write(b" ")
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    with agent(drip) as (url, _):
        started = time.monotonic()
        assert estop(hub(url)).status_code == 504
        assert time.monotonic() - started < 2


def test_estop_reaches_the_last_worker_when_all_others_are_dead():
    with fake_agent() as (dead, _):
        pass
    with fake_agent(body={"ok": True}) as (url, seen):
        client = hub(dead, dead, url)
        assert estop(client, "w0").status_code == 502
        assert estop(client, "w2").json() == {"ok": True}
    assert [(method, path) for method, path, _ in seen] == [("POST", "/command")]


@pytest.mark.parametrize(
    "path",
    [
        "/app/../api/fleet",
        "/app/%2e%2e/api/fleet",
        "/app/..%2fapi%2ffleet",
        "/app//api/fleet",
        "/app/shared/../../api/fleet",
        "/app/%2e%2e/api/worker/logs?worker=w0",
        "/app/%2e%2e/api/worker/screenshot?worker=w0",
    ],
)
def test_the_public_app_prefix_never_opens_an_api_path(path):
    with fake_agent() as (url, seen):
        client = hub(url)
        del client.headers["Authorization"]
        assert client.get(path).status_code in (401, 404)
    assert seen == []
