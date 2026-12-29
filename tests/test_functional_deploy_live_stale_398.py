import json
import shutil
import tempfile
import time
from pathlib import Path

import pytest
from test_deploy_cli import TOKEN, agent_env, free_port, health, process, script, wait_for

from mlc.deploy.checks import failed_check, reported_live_mode
from mlc.deploy.hosts import Host


@pytest.fixture
def ipc_root():
    root = Path(tempfile.mkdtemp(prefix="mlcd", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize(
    ("age_s", "bot", "failure"),
    [
        (-3600, "ok", "live_mode is True"),
        (60, "stale", "status is 'stale'"),
    ],
)
def test_a_live_bot_is_refused_whether_its_snapshot_is_fresh_or_stale(
    ipc_root, age_s, bot, failure
):
    source = ipc_root / "bot.json"
    argv = [
        script("mlc-fake-bot"),
        "--scenario=hunt",
        f"--state-endpoint=ipc://{ipc_root}/telemetry",
        f"--command-endpoint=ipc://{ipc_root}/bot-command",
        f"--state-file={source}",
    ]
    with process(argv, agent_env(ipc_root, "bot", 0), ipc_root / "bot.out"):
        wait_for("fake bot state", source.exists)
        snapshot = json.loads(source.read_text())
    assert snapshot["bot"]["live_mode"] is False
    snapshot["bot"]["live_mode"] = True
    snapshot["ts"] = time.time() - age_s
    (ipc_root / "live.json").write_text(json.dumps(snapshot))
    port = free_port()
    with process([script("mlc-agent")], agent_env(ipc_root, "live", port), ipc_root / "agent.out"):
        wait_for("agent", lambda: (health(port) or {}).get("bot") == bot)
        host = Host("laptop1", "127.0.0.1", port)
        assert failure in failed_check(host, TOKEN, 2, bot_optional=True)
        assert reported_live_mode(host, TOKEN, 2) is True
