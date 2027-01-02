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
        except (FileNotFoundError, ProcessLookupError):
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
    return stat.rpartition(")")[2].split()[0] in ("Z", "X")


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


def change_stat(monkeypatch, pid, change):
    real = Path.read_text

    def changed(path, *args, **kwargs):
        text = real(path, *args, **kwargs)
        return change(text) if str(path) == f"/proc/{pid}/stat" else text

    monkeypatch.setattr(Path, "read_text", changed)


@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_a_process_whose_stat_cannot_be_read_fails_the_scan(holder, monkeypatch, error):
    def refused(_):
        raise error("stat refused")

    change_stat(monkeypatch, holder, refused)
    with pytest.raises(error, match="stat refused"):
        scan_route_netlink()


@pytest.mark.parametrize("error", [FileNotFoundError, ProcessLookupError])
def test_a_process_that_exits_before_its_stat_is_read_is_skipped(holder, monkeypatch, error):
    def gone(_):
        raise error("gone")

    assert holder in descendants(os.getpid())
    change_stat(monkeypatch, holder, gone)
    scanned, _, unread = scan_route_netlink()
    assert holder not in pids(scanned)
    assert unread == []


@pytest.mark.parametrize(
    ("state", "exited"), [("Z", True), ("X", True), ("R", False), ("S", False), ("D", False)]
)
def test_only_an_exited_state_excuses_an_unreadable_process(holder, monkeypatch, state, exited):
    def in_state(text):
        name, _, fields = text.rpartition(")")
        return f"{name}) {state} {fields.split(maxsplit=1)[1]}"

    change_stat(monkeypatch, holder, in_state)
    refuse_open_files(monkeypatch, holder, "iterdir", PermissionError)
    assert holder in descendants(os.getpid())
    scanned, _, unread = scan_route_netlink()
    assert holder not in pids(scanned)
    assert pids(unread) == ([] if exited else [holder])


@pytest.mark.parametrize("reaped_at", ["stat", "fd"])
def test_a_process_reaped_during_the_scan_does_not_hide_a_netlink_socket(
    holder, monkeypatch, reaped_at
):
    with subprocess.Popen(  # noqa: S603 - this interpreter on a fixed script, no shell
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE
    ) as proc:
        assert proc.pid in descendants(os.getpid())
        method = "read_text" if reaped_at == "stat" else "iterdir"
        real = getattr(Path, method)
        reaped = []

        def reap_first(path, *args, **kwargs):
            if str(path) == f"/proc/{proc.pid}/{reaped_at}" and not reaped:
                proc.kill()
                proc.wait()
                reaped.append(path)
            return real(path, *args, **kwargs)

        monkeypatch.setattr(Path, method, reap_first)
        scanned, holders, unread = scan_route_netlink()
    assert len(reaped) == 1
    assert proc.pid not in pids(scanned)
    assert holder in pids(holders)
    assert unread == []


@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_a_refused_stat_is_not_taken_as_an_exit(holder, monkeypatch, error):
    def refused(_):
        raise error("stat refused")

    assert not has_exited(holder)
    change_stat(monkeypatch, holder, refused)
    with pytest.raises(error, match="stat refused"):
        has_exited(holder)
