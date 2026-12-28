import json
import os
import secrets
import signal
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
import pytest
from test_agent_end_to_end import agent_env, bot_argv, free_port, process, script, wait_for

REPO = Path(__file__).resolve().parents[1]
WORKERS = ("worker-a", "worker-b")


def hub_env(root, port, agent_token, targets, token_file, bind="127.0.0.1"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
    return env | {
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
        "MLC_HUB_BIND": bind,
        "MLC_HUB_PORT": str(port),
        "MLC_HUB_TOKEN_FILE": str(token_file),
        "MLC_HUB_TARGETS": str(targets),
        "MLC_HUB_AGENT_TIMEOUT": "1",
        "MLC_TOKEN": agent_token,
    }


def rows(client, auth):
    try:
        reply = client.get("/api/fleet", headers=auth)
    except httpx.TransportError:
        return None
    return (
        {row["name"]: row for row in reply.json()["workers"]} if reply.status_code == 200 else None
    )


def statuses(client, auth, wanted):
    def probe():
        found = rows(client, auth)
        return found if found and {n: r["status"] for n, r in found.items()} == wanted else None

    return wait_for(f"fleet {wanted}", probe)


def start_fleet(stack, root, agent_token):
    agents = {}
    for name in WORKERS:
        work = root / name
        work.mkdir()
        port = free_port()
        stack.enter_context(process(bot_argv(work), os.environ.copy(), work / "bot.out"))
        env = agent_env(work, port, agent_token, "http://127.0.0.1:9")
        agents[name] = (
            port,
            stack.enter_context(process([script("mlc-agent")], env, work / "agent.out")),
        )
    targets = root / "agents.json"
    groups = [
        {"targets": [f"127.0.0.1:{p}"], "labels": {"worker": n}} for n, (p, _) in agents.items()
    ]
    targets.write_text(json.dumps(groups))
    return agents, targets


def test_fleet_over_two_fake_workers_with_one_killed(ipc_root):
    agent_token = secrets.token_hex(32)
    hub_token = secrets.token_hex(32)
    token_file = ipc_root / "hub.token"
    token_file.write_text(hub_token + "\n")
    hub_port = free_port()
    auth = {"Authorization": f"Bearer {hub_token}"}
    with ExitStack() as stack:
        agents, targets = start_fleet(stack, ipc_root, agent_token)
        env = hub_env(ipc_root, hub_port, agent_token, targets, token_file)
        hub = stack.enter_context(process([script("mlc-hub")], env, ipc_root / "hub.out"))
        client = stack.enter_context(
            httpx.Client(base_url=f"http://127.0.0.1:{hub_port}", trust_env=False)
        )

        fleet = statuses(client, auth, dict.fromkeys(WORKERS, "ok"))
        for name in WORKERS:
            assert fleet[name]["health"] == {"agent": "ok", "bot": "ok"}
            assert fleet[name]["live_mode"] is False
            assert fleet[name]["bot_state"]
            assert fleet[name]["state_age_s"] < 5
        assert client.get("/api/fleet").status_code == 401
        wrong = {"Authorization": f"Bearer {secrets.token_hex(32)}"}
        assert client.get("/api/fleet", headers=wrong).status_code == 401

        _, paused = agents["worker-b"]
        paused.send_signal(signal.SIGSTOP)
        try:
            started = time.monotonic()
            fleet = rows(client, auth)
            assert time.monotonic() - started < 3
            assert fleet["worker-b"]["status"] == "stale"
            assert fleet["worker-b"]["live_mode"] is None
            assert fleet["worker-a"]["status"] == "ok"
        finally:
            paused.send_signal(signal.SIGCONT)
        statuses(client, auth, dict.fromkeys(WORKERS, "ok"))

        paused.kill()
        paused.wait(5)
        started = time.monotonic()
        fleet = statuses(client, auth, {"worker-a": "ok", "worker-b": "unreachable"})
        assert time.monotonic() - started < 3
        assert fleet["worker-a"]["live_mode"] is False
        assert fleet["worker-b"]["last_ok_age_s"] >= 0
        assert hub.poll() is None, (ipc_root / "hub.out").read_text()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"MLC_HUB_BIND": "0.0.0.0"}, "binds 127.0.0.1 only"),  # noqa: S104 refused input
        ({"MLC_HUB_BIND": "100.64.0.10"}, "binds 127.0.0.1 only"),
        ({"MLC_HUB_TOKEN_FILE": str(REPO / "pyproject.toml")}, "outside the repo"),
        ({"MLC_HUB_TOKEN_FILE": ""}, "MLC_HUB_TOKEN_FILE is not set"),
        ({"MLC_TOKEN": ""}, "MLC_TOKEN is not set"),
        ({"MLC_HUB_AGENT_TIMEOUT": "nan"}, "MLC_HUB_AGENT_TIMEOUT"),
        ({"MLC_HUB_TARGETS": "/nonexistent/agents.json"}, "not readable"),
    ],
)
def test_hub_refuses_to_start(ipc_root, change, message):
    token_file = ipc_root / "hub.token"
    token_file.write_text(secrets.token_hex(32))
    targets = ipc_root / "agents.json"
    targets.write_text("[]")
    env = hub_env(ipc_root, free_port(), secrets.token_hex(32), targets, token_file) | change
    argv = [script("mlc-hub")]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603 - fixed argv from this test
    assert done.returncode != 0
    assert message in done.stderr


def test_hub_refuses_the_agent_token_as_hub_token(ipc_root):
    token = secrets.token_hex(32)
    token_file = ipc_root / "hub.token"
    token_file.write_text(token)
    targets = ipc_root / "agents.json"
    targets.write_text("[]")
    env = hub_env(ipc_root, free_port(), token, targets, token_file)
    argv = [script("mlc-hub")]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603 - fixed argv from this test
    assert done.returncode != 0
    assert "must differ from the agent token" in done.stderr
    assert token not in done.stderr
