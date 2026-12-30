import copy
import json
import shutil
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path

import pytest
from live_snapshot import write_live_snapshot
from test_deploy_cli import TOKEN, health, start_agent, wait_for

from mlc.contract import validate
from mlc.deploy.checks import failed_check, reported_live_mode
from mlc.deploy.hosts import Host
from mlc.sim.fake_bot import FakeBot


@pytest.fixture
def ipc_root():
    root = Path(tempfile.mkdtemp(prefix="mlcd", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("age_s", [0, 60])
def test_helper_dates_a_valid_live_snapshot_at_write_time_and_keeps_its_input(tmp_path, age_s):
    snapshot = FakeBot().step(now=time.time() + 3600)
    original = copy.deepcopy(snapshot)
    path = tmp_path / "live.json"
    before = time.time()
    write_live_snapshot(path, snapshot, age_s)
    after = time.time()
    written = validate("state", json.loads(path.read_text()))
    assert before - age_s <= written["ts"] <= after - age_s
    assert written["bot"]["live_mode"] is True
    assert snapshot == original
    assert snapshot["bot"]["live_mode"] is False
    assert list(tmp_path.iterdir()) == [path]


def test_rewriting_an_aged_live_snapshot_makes_the_check_name_live_mode_again(ipc_root):
    path = ipc_root / "live.json"
    snapshot = FakeBot().step()
    write_live_snapshot(path, snapshot, 60)
    with ExitStack() as stack:
        _, port = start_agent(stack, ipc_root, "live")
        wait_for("stale", lambda: (health(port) or {}).get("bot") == "stale")
        host = Host("laptop1", "127.0.0.1", port)
        assert "status is 'stale'" in failed_check(host, TOKEN, 2, bot_optional=True)
        assert reported_live_mode(host, TOKEN, 2) is True
        write_live_snapshot(path, json.loads(path.read_text()))
        assert "live_mode is True" in failed_check(host, TOKEN, 2, bot_optional=True)
        assert reported_live_mode(host, TOKEN, 2) is True


def test_agent_never_sees_a_half_written_snapshot_while_it_is_rewritten(ipc_root):
    path = ipc_root / "live.json"
    snapshot = FakeBot().step()
    write_live_snapshot(path, snapshot)
    done = threading.Event()
    rewrites = []

    def rewrite():
        while not done.is_set():
            write_live_snapshot(path, snapshot)
            rewrites.append(1)

    with ExitStack() as stack:
        _, port = start_agent(stack, ipc_root, "live")
        writer = threading.Thread(target=rewrite, daemon=True)
        writer.start()
        try:
            wait_for("agent", lambda: (health(port) or {}).get("bot") == "ok")
            seen = {health(port)["bot"] for _ in range(200)}
        finally:
            done.set()
            writer.join(5)
    assert len(rewrites) > 200
    assert seen == {"ok"}
