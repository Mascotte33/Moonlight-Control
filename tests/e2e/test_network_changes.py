import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

NETLINK_ROUTE = "0"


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


def route_netlink_holders():
    table = Path("/proc/net/netlink").read_text().splitlines()[1:]
    inodes = {f"socket:[{row.split()[-1]}]" for row in table if row.split()[1] == NETLINK_ROUTE}
    holders = []
    for pid in descendants(os.getpid()):
        try:
            for fd in Path(f"/proc/{pid}/fd").iterdir():
                if os.readlink(fd) in inodes:
                    holders.append(Path(f"/proc/{pid}/cmdline").read_text().replace("\0", " "))
        except OSError:
            continue
    return holders


@pytest.mark.parametrize("channel", [None, "chromium"])
def test_the_browser_cannot_watch_network_interfaces(channel):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        try:
            page = browser.new_page()
            page.goto("data:text/html,<p>loaded</p>")
            assert any(
                "chrom" in Path(f"/proc/{p}/comm").read_text() for p in descendants(os.getpid())
            )
            assert route_netlink_holders() == []
        finally:
            browser.close()
