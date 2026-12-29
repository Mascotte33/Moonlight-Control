"""Phase 3 gate: the real mlc-fake-bot and mlc-agent processes, driven as a client drives them."""

import json
import os
import secrets
import shutil
import subprocess
import sysconfig
import time
from contextlib import ExitStack, contextmanager

import httpx
import pytest
from own_port import start_on_own_port
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

DEADLINE_S = 20.0


def script(name):
    path = shutil.which(name, path=sysconfig.get_path("scripts"))
    assert path, f"{name} is not installed; run `uv sync`"
    return path


def wait_for(what, probe):
    deadline = time.monotonic() + DEADLINE_S
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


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


def agent_env(ipc_root, port, token):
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


def start_agent(stack, ipc_root, token):
    log = ipc_root / "agent.out"

    def launch(port):
        env = agent_env(ipc_root, port, token)
        return stack.enter_context(process([script("mlc-agent")], env, log))

    return start_on_own_port(launch, log)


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
    token = secrets.token_hex(32)
    auth = {"Authorization": f"Bearer {token}"}
    log_lines = ["bot started", "hunting", "last line"]
    (ipc_root / "bot.log").write_text("\n".join(log_lines) + "\n")

    procs = {}
    with process(bot_argv(ipc_root), os.environ.copy(), ipc_root / "bot.out") as bot:
        wait_for("the bot state file", (ipc_root / "state.json").exists)
        with ExitStack() as stack:
            agent, port = start_agent(stack, ipc_root, token)
            ws_url = f"ws://127.0.0.1:{port}/ws/state"
            client = stack.enter_context(
                httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False)
            )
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

            with connect(ws_url, additional_headers=auth, proxy=None) as stream:
                next_state(stream, "running", seen)

                command(client, auth, "pause")
                next_state(stream, "paused", seen)
                seen.append(http_state(client, auth))
                assert seen[-1]["snapshot"]["bot"]["state"] == "paused"

                command(client, auth, "resume")
                next_state(stream, "running", seen)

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

            metrics = client.get("/metrics", headers=auth).text
            assert 'mlc_bot_state{state="stopped"} 1\n' in metrics

            assert [p["snapshot"]["bot"]["live_mode"] for p in seen] == [False] * len(seen)

    assert [p.poll() is not None for p in procs.values()] == [True, True]
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/health", trust_env=False)
