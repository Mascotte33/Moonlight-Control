import json
import shutil
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import pytest
from live_snapshot import write_live_snapshot
from test_deploy_cli import TOKEN, agent_env, health, process, script, start_agent, wait_for

from mlc.deploy.checks import _get, failed_check, reported_live_mode
from mlc.deploy.hosts import Host


@pytest.fixture
def ipc_root():
    root = Path(tempfile.mkdtemp(prefix="mlcd", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize(
    ("age_s", "bot", "failure"),
    [
        (0, "ok", "live_mode is True"),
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
    live = ipc_root / "live.json"

    def reports_bot():
        write_live_snapshot(live, snapshot, age_s)
        return (health(port) or {}).get("bot") == bot

    with ExitStack() as stack:
        _, port = start_agent(stack, ipc_root, "live")
        wait_for("agent", reports_bot)
        host = Host("laptop1", "127.0.0.1", port)
        assert _get(host, "/state", TOKEN, 2)["snapshot"]["ts"] <= time.time()
        write_live_snapshot(live, snapshot, age_s)
        assert failure in failed_check(host, TOKEN, 2, bot_optional=True)
        assert reported_live_mode(host, TOKEN, 2) is True
