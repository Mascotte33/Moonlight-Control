import copy
import json
import shutil
import tempfile
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from live_snapshot import write_live_snapshot
from test_deploy_cli import TOKEN, health, read_health, start_agent, wait_for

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


def bot_health(port, timeout_s=30):
    return read_health(port, timeout_s)["bot"]


def read_while_rewritten(read, rewrites, deadline_s=60.0, clock=time.monotonic):
    deadline = clock() + deadline_s
    answers = []
    while len(answers) < 200 or len(rewrites) <= 200:
        counts = f"{len(answers)} reads and {len(rewrites)} rewrites"
        assert clock() < deadline, f"timed out after {counts}"
        answers.append(read())
    return answers


@pytest.mark.parametrize(("every", "added", "reads"), [(3, 1, 603), (1, 10, 200)])
def test_reading_stops_only_after_enough_reads_and_rewrites(every, added, reads):
    calls, rewrites = [], []

    def read():
        calls.append(1)
        if len(calls) % every == 0:
            rewrites.extend([1] * added)

    assert len(read_while_rewritten(read, rewrites)) == reads


def test_reading_gives_up_at_the_deadline_and_names_both_counts():
    now = [100.0]

    def read():
        now[0] += 1

    with pytest.raises(AssertionError, match="timed out after 5 reads and 7 rewrites"):
        read_while_rewritten(read, [1] * 7, deadline_s=5, clock=lambda: now[0])


@pytest.fixture
def slow_agent():
    release = threading.Event()

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):
            release.wait(10)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Slow)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    release.set()
    server.shutdown()
    server.server_close()
    thread.join(5)


def test_a_reply_that_never_comes_ends_the_reading_with_a_connection_error(slow_agent):
    calls = []

    def read():
        calls.append(1)
        return bot_health(slow_agent, timeout_s=0.2)

    with pytest.raises(OSError, match="timed out"):
        read_while_rewritten(read, [])
    assert calls == [1]


@pytest.mark.parametrize("write_delay_s", [0, 0.02])
def test_agent_never_sees_a_half_written_snapshot_while_it_is_rewritten(ipc_root, write_delay_s):
    path = ipc_root / "live.json"
    snapshot = FakeBot().step()
    write_live_snapshot(path, snapshot)
    done = threading.Event()
    rewrites = []

    def rewrite():
        while not done.is_set():
            write_live_snapshot(path, snapshot)
            rewrites.append(1)
            time.sleep(write_delay_s)

    with ExitStack() as stack:
        _, port = start_agent(stack, ipc_root, "live")
        writer = threading.Thread(target=rewrite, daemon=True)
        writer.start()
        try:
            wait_for("agent", lambda: (health(port) or {}).get("bot") == "ok")
            seen = set(read_while_rewritten(lambda: bot_health(port), rewrites))
        finally:
            done.set()
            writer.join(5)
    assert len(rewrites) > 200
    assert seen == {"ok"}
