import itertools
import json
import os
import re
import subprocess
import sys
import threading
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from e2e.test_early_estop import APP_NOT_LOADED, PAGE_NOT_LOADED
from e2e.test_network_changes import HOLDER, pids, scan_route_netlink
from test_escalation_policy import PWSH, _run, colour
from test_functional_live_snapshot_425 import bot_health, read_while_rewritten

OLD, MID, NEW = (f"2026-12-28T22:{minute}:00Z" for minute in ("00", "10", "20"))


@pytest.fixture
def children():
    with ExitStack() as stack:
        found = []
        for code in ("print('ready', flush=True); input()", HOLDER):
            proc = stack.enter_context(
                subprocess.Popen(  # noqa: S603 - this interpreter on a fixed script, no shell
                    [sys.executable, "-c", code],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                )
            )
            stack.callback(proc.kill)
            assert proc.stdout.readline() == "ready\n"
            found.append(proc.pid)
        yield found


@pytest.mark.parametrize("error", [PermissionError, ProcessLookupError, FileNotFoundError])
def test_an_unreadable_process_does_not_hide_the_socket_of_a_later_one(
    children, monkeypatch, error
):
    unreadable, holder = children
    real = Path.iterdir

    def refused(path):
        if path == Path(f"/proc/{unreadable}/fd"):
            raise error(path)
        return real(path)

    monkeypatch.setattr(Path, "iterdir", refused)
    scanned, holders, unread = scan_route_netlink()
    assert unreadable not in pids(scanned)
    assert pids(unread) == [unreadable]
    assert holder in pids(holders)


def test_every_closed_file_but_the_socket_still_names_the_holder(children, monkeypatch):
    holder = children[1]
    real = os.readlink

    def only_sockets(path, **kwargs):
        target = real(path, **kwargs)
        if str(path).startswith(f"/proc/{holder}/fd/") and not target.startswith("socket:"):
            raise FileNotFoundError(path)
        return target

    monkeypatch.setattr(os, "readlink", only_sockets)
    assert holder in pids(scan_route_netlink()[1])


@pytest.mark.parametrize(("what", "page_matches"), [("page", True), ("app", False)])
def test_only_the_phone_wording_accepts_the_app(what, page_matches):
    text = f"E-STOP FAILED: the {what} did not load, nothing was sent. Reload the page"
    assert bool(re.search(PAGE_NOT_LOADED, text)) is page_matches
    assert re.search(APP_NOT_LOADED, text)


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize(
    ("later", "expected"),
    [
        ([("SKIPPED", MID)], "red"),
        ([("SKIPPED", MID), ("SKIPPED", NEW)], "red"),
        ([("SKIPPED", MID), ("SUCCESS", NEW)], "green"),
        ([("SUCCESS", MID), ("SKIPPED", NEW)], "green"),
    ],
)
def test_only_a_run_that_ran_replaces_a_failure_in_any_order(later, expected):
    checks = [_run("python", "CI", result, at) for result, at in [("FAILURE", OLD), *later]]
    for order in itertools.permutations(checks):
        assert colour(list(order)) == expected


@pytest.fixture
def agent_that_hangs_on_the_fourth_read():
    release = threading.Event()
    served = []

    class Agent(BaseHTTPRequestHandler):
        def do_GET(self):
            served.append(self.path)
            if len(served) == 4:
                release.wait(10)
                return
            body = json.dumps({"bot": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Agent)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], served
    release.set()
    server.shutdown()
    server.server_close()
    thread.join(5)


def test_one_hung_reply_after_good_ones_is_neither_dropped_nor_retried(
    agent_that_hangs_on_the_fourth_read,
):
    port, served = agent_that_hangs_on_the_fourth_read
    answers = []

    def read():
        answers.append(bot_health(port, timeout_s=1))

    with pytest.raises(OSError, match="timed out"):
        read_while_rewritten(read, [])
    assert answers == ["ok"] * 3
    assert served == ["/health"] * 4
