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
held.bind((0, 0))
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


def scan_route_netlink():
    table = Path("/proc/net/netlink").read_text().splitlines()[1:]
    inodes = {f"socket:[{row.split()[-1]}]" for row in table if row.split()[1] == NETLINK_ROUTE}
    scanned, holders = [], []
    for pid in descendants(os.getpid()):
        command = f"{pid} {proc_text(pid, 'cmdline')}"
        try:
            files = open_files(pid)
        except OSError:
            continue
        scanned.append(command)
        if files & inodes:
            holders.append(command)
    return scanned, holders


@pytest.mark.parametrize("channel", [None, "chromium"])
def test_the_browser_cannot_watch_network_interfaces(channel):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        try:
            page = browser.new_page()
            page.goto("data:text/html,<p>loaded</p>")
            assert any("chrom" in proc_text(p, "comm") for p in descendants(os.getpid()))
            scanned, holders = scan_route_netlink()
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
    _, holders = scan_route_netlink()
    assert len(closed) == 1
    assert pids(holders) == [holder]


@pytest.mark.parametrize("error", [FileNotFoundError, ProcessLookupError, PermissionError])
def test_an_unreadable_command_line_does_not_hide_a_netlink_socket(holder, monkeypatch, error):
    real = Path.read_text

    def unreadable(path, *args, **kwargs):
        if path.name in ("cmdline", "comm"):
            raise error(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)
    assert proc_text(holder, "comm") == ""
    _, holders = scan_route_netlink()
    assert pids(holders) == [holder]


@pytest.mark.parametrize("broken", ["iterdir", "readlink"])
def test_a_process_that_cannot_be_read_is_never_counted_as_scanned(holder, monkeypatch, broken):
    assert holder in pids(scan_route_netlink()[0])
    target = Path if broken == "iterdir" else os
    real = getattr(target, broken)

    def refused(path, *args, **kwargs):
        if str(path).startswith(f"/proc/{holder}/fd"):
            raise PermissionError(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(target, broken, refused)
    assert holder not in pids(scan_route_netlink()[0])
