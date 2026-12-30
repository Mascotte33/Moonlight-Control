import os
import subprocess
import sys
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

NETLINK_ROUTE = "0"
NETWORK_SERVICE = "network.mojom.NetworkService"
HOLDER = """
import socket
held = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0)
held.bind((0, 1))
print("ready", flush=True)
input()
"""


def descendants(root):
    children = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            parent = int(stat.read_text().rpartition(")")[2].split()[1])
        except OSError:
            continue
        children.setdefault(parent, []).append(int(stat.parent.name))
    pending = [root]
    while pending:
        found = children.get(pending.pop(), [])
        pending += found
        yield from found


def proc_text(pid, name):
    try:
        return Path(f"/proc/{pid}/{name}").read_text().replace("\0", " ")
    except OSError:
        return ""


def open_files(pid):
    found = set()
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            found.add(os.readlink(fd))
        except FileNotFoundError:
            continue
    return found


def has_exited(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return stat.rpartition(")")[2].split()[0] == "Z"


def scan_route_netlink():
    table = Path("/proc/net/netlink").read_text().splitlines()[1:]
    inodes = {f"socket:[{row.split()[-1]}]" for row in table if row.split()[1] == NETLINK_ROUTE}
    scanned, holders, unread = [], [], []
    for pid in descendants(os.getpid()):
        command = f"{pid} {proc_text(pid, 'cmdline')}"
        try:
            files = open_files(pid)
        except OSError:
            if not has_exited(pid):
                unread.append(command)
            continue
        scanned.append(command)
        if files & inodes:
            holders.append(command)
    return scanned, holders, unread


@pytest.mark.parametrize("channel", [None, "chromium"])
def test_the_browser_cannot_watch_network_interfaces(channel):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        try:
            page = browser.new_page()
            page.goto("data:text/html,<p>loaded</p>")
            assert any("chrom" in proc_text(p, "comm") for p in descendants(os.getpid()))
            scanned, holders, unread = scan_route_netlink()
            assert unread == []
            assert any(NETWORK_SERVICE in command for command in scanned), scanned
            assert holders == []
        finally:
            browser.close()


@pytest.fixture
def holder():
    with subprocess.Popen(  # noqa: S603 - this interpreter on a fixed script, no shell
        [sys.executable, "-c", HOLDER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            assert proc.stdout.readline() == "ready\n"
            yield proc.pid
        finally:
            proc.kill()


def pids(commands):
    return [int(command.split()[0]) for command in commands]


def test_a_file_that_closes_during_the_scan_does_not_hide_a_netlink_socket(holder, monkeypatch):
    real = os.readlink
    closed = []

    def first_one_closed(path, **kwargs):
        if not closed and str(path).startswith(f"/proc/{holder}/fd/"):
            closed.append(path)
            raise FileNotFoundError(path)
        return real(path, **kwargs)

    monkeypatch.setattr(os, "readlink", first_one_closed)
    _, holders, _ = scan_route_netlink()
    assert len(closed) == 1
    assert holder in pids(holders)


@pytest.mark.parametrize("error", [FileNotFoundError, ProcessLookupError, PermissionError])
def test_an_unreadable_command_line_does_not_hide_a_netlink_socket(holder, monkeypatch, error):
    real = Path.read_text

    def unreadable(path, *args, **kwargs):
        if path.name in ("cmdline", "comm"):
            raise error(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)
    assert proc_text(holder, "comm") == ""
    _, holders, _ = scan_route_netlink()
    assert holder in pids(holders)


def refuse_open_files(monkeypatch, pid, broken, error):
    target = Path if broken == "iterdir" else os
    real = getattr(target, broken)

    def refused(path, *args, **kwargs):
        if str(path).startswith(f"/proc/{pid}/fd"):
            raise error(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(target, broken, refused)


@pytest.mark.parametrize("error", [PermissionError, ProcessLookupError, OSError])
@pytest.mark.parametrize("broken", ["iterdir", "readlink"])
def test_a_running_process_that_cannot_be_read_is_reported(holder, monkeypatch, broken, error):
    scanned, _, unread = scan_route_netlink()
    assert holder in pids(scanned)
    assert unread == []
    refuse_open_files(monkeypatch, holder, broken, error)
    scanned, _, unread = scan_route_netlink()
    assert holder not in pids(scanned)
    assert pids(unread) == [holder]


def test_a_process_that_has_exited_is_not_reported_as_unread(monkeypatch):
    with subprocess.Popen([sys.executable, "-c", ""]) as proc:  # noqa: S603 - fixed argv
        os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
        assert proc.pid in descendants(os.getpid())
        refuse_open_files(monkeypatch, proc.pid, "iterdir", PermissionError)
        scanned, _, unread = scan_route_netlink()
        assert proc.pid not in pids(scanned)
        assert unread == []
    assert has_exited(proc.pid)
