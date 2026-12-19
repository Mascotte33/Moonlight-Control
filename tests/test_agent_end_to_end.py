"""Phase 3 gate: the real mlc-fake-bot and mlc-agent processes, driven as a client drives them."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sysconfig
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

TELEGRAM_TOKEN = "123456:end-to-end-fake"  # noqa: S105 - token of the local fake endpoint
CHAT_ID = "4242"
DEADLINE_S = 20.0


def script(name):
    path = shutil.which(name, path=sysconfig.get_path("scripts"))
    assert path, f"{name} is not installed; run `uv sync`"
    return path


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(what, probe):
    deadline = time.monotonic() + DEADLINE_S
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


@contextmanager
def fake_telegram():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, json.loads(body)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@contextmanager
def process(argv, env, output):
    with output.open("w") as sink:
        proc = subprocess.Popen(argv, env=env, stdout=sink, stderr=subprocess.STDOUT)  # noqa: S603 - fixed argv from this test, no shell
        try:
            yield proc
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)


def agent_env(ipc_root, port, token, telegram_url):
    dropped = ("MLC_", "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    return env | {
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
        "MLC_BIND": "127.0.0.1",
        "MLC_PORT": str(port),
        "MLC_TOKEN": token,
        "MLC_STATE_FILE": str(ipc_root / "state.json"),
        "MLC_COMMAND_ENDPOINT": f"ipc://{ipc_root}/command",
        "MLC_LOG_FILE": str(ipc_root / "bot.log"),
        "MLC_TELEGRAM_TOKEN": TELEGRAM_TOKEN,
        "MLC_TELEGRAM_CHAT_ID": CHAT_ID,
        "MLC_TELEGRAM_API": telegram_url,
    }


def bot_argv(ipc_root):
    return [
        script("mlc-fake-bot"),
        "--scenario=hunt",
        "--rate=20",
        f"--state-endpoint=ipc://{ipc_root}/telemetry",
        f"--command-endpoint=ipc://{ipc_root}/command",
        f"--state-file={ipc_root / 'state.json'}",
    ]


def healthy(client, procs, ipc_root):
    for name, proc in procs.items():
        assert proc.poll() is None, (ipc_root / f"{name}.out").read_text()
    try:
        return client.get("/health").json()["bot"] == "ok"
    except httpx.TransportError:
        return False


def ws_refusal(url, headers):
    with pytest.raises(InvalidStatus) as refused:
        with connect(url, additional_headers=headers, proxy=None):
            pass
    return refused.value.response.status_code


def assert_refused_without_token(client, ws_url):
    routes = [
        ("GET", "/state"),
        ("GET", "/logs"),
        ("GET", "/metrics"),
        ("GET", "/screenshot"),
        ("POST", "/command"),
        ("GET", "/openapi.json"),
        ("GET", "/docs"),
        ("GET", "/redoc"),
    ]
    for headers in ({}, {"Authorization": f"Bearer {secrets.token_hex(32)}"}):
        for method, path in routes:
            body = {"cmd": "estop"} if method == "POST" else None
            reply = client.request(method, path, headers=headers, json=body)
            assert reply.status_code == 401, f"{method} {path} {headers.keys()}"
        assert ws_refusal(ws_url, headers) == 403


def next_state(stream, wanted, seen):
    def probe():
        payload = json.loads(stream.recv(timeout=DEADLINE_S))
        seen.append(payload)
        return payload["status"] == "ok" and payload["snapshot"]["bot"]["state"] == wanted

    wait_for(f"WS state {wanted}", probe)


def command(client, auth, cmd):
    reply = client.post("/command", headers=auth, json={"cmd": cmd})
    assert reply.status_code == 200, reply.text
    assert reply.json()["ok"] is True, reply.text
    return reply.json()


def http_state(client, auth):
    payload = client.get("/state", headers=auth).json()
    assert payload["status"] == "ok"
    return payload


def test_agent_and_fake_bot_end_to_end(ipc_root):
    port = free_port()
    token = secrets.token_hex(32)
    auth = {"Authorization": f"Bearer {token}"}
    ws_url = f"ws://127.0.0.1:{port}/ws/state"
    log_lines = ["bot started", "hunting", "last line"]
    (ipc_root / "bot.log").write_text("\n".join(log_lines) + "\n")

    with fake_telegram() as (telegram_url, alerts):
        env = agent_env(ipc_root, port, token, telegram_url)
        procs = {}
        with process(bot_argv(ipc_root), env, ipc_root / "bot.out") as bot:
            wait_for("the bot state file", (ipc_root / "state.json").exists)
            with (
                process([script("mlc-agent")], env, ipc_root / "agent.out") as agent,
                httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client,
            ):
                procs |= {"bot": bot, "agent": agent}
                wait_for("a healthy agent", lambda: healthy(client, procs, ipc_root))

                assert_refused_without_token(client, ws_url)

                served = set(client.get("/openapi.json", headers=auth).json()["paths"])
                assert served == {
                    "/health",
                    "/state",
                    "/command",
                    "/logs",
                    "/metrics",
                    "/screenshot",
                }
                metrics = client.get("/metrics", headers=auth)
                assert metrics.headers["content-type"].startswith("text/plain; version=0.0.4")
                assert 'mlc_bot_status{status="ok"} 1\n' in metrics.text
                assert "mlc_live_mode 0\n" in metrics.text

                seen = [http_state(client, auth)]
                assert seen[0]["snapshot"]["bot"]["state"] == "running"
                assert alerts == []

                with connect(ws_url, additional_headers=auth, proxy=None) as stream:
                    next_state(stream, "running", seen)

                    command(client, auth, "pause")
                    next_state(stream, "paused", seen)
                    seen.append(http_state(client, auth))
                    assert seen[-1]["snapshot"]["bot"]["state"] == "paused"

                    command(client, auth, "resume")
                    next_state(stream, "running", seen)

                    assert alerts == []
                    command(client, auth, "estop")
                    next_state(stream, "stopped", seen)

                seen.append(http_state(client, auth))
                assert seen[-1]["snapshot"]["bot"]["state"] == "stopped"
                seen.append(command(client, auth, "get_snapshot"))

                logs = client.get("/logs", headers=auth, params={"lines": 2})
                assert logs.json() == {"lines": log_lines[-2:], "truncated": False}

                shot = client.get("/screenshot", headers=auth)
                assert shot.status_code == 503
                assert shot.json() == {"detail": "no display (DISPLAY is not set)"}

                wait_for("the Telegram alert", lambda: alerts)
                assert alerts == [
                    (
                        f"/bot{TELEGRAM_TOKEN}/sendMessage",
                        {
                            "chat_id": CHAT_ID,
                            "text": "Moonlight needs attention: bot state stopped",
                        },
                    )
                ]

                assert [p["snapshot"]["bot"]["live_mode"] for p in seen] == [False] * len(seen)

        assert [p.poll() is not None for p in procs.values()] == [True, True]
        with pytest.raises(httpx.ConnectError):
            httpx.get(f"http://127.0.0.1:{port}/health", trust_env=False)
