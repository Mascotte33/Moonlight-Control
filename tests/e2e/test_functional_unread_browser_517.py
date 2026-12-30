import re
from pathlib import Path

import pytest
from e2e.test_network_changes import (
    NETWORK_SERVICE,
    has_exited,
    proc_text,
)
from e2e.test_network_changes import (
    test_the_browser_cannot_watch_network_interfaces as browser_check,
)

BROWSER_PROCESSES = {
    "main": lambda command: "--type=" not in command,
    "renderer": lambda command: "--type=renderer" in command,
    "network": lambda command: NETWORK_SERVICE in command,
}


@pytest.mark.parametrize("kind", BROWSER_PROCESSES)
def test_the_browser_check_fails_when_one_browser_process_cannot_be_read(monkeypatch, kind):
    real = Path.iterdir
    refused = []

    def refuse(path):
        found = re.fullmatch(r"/proc/(\d+)/fd", str(path))
        if found and "chrom" in proc_text(found[1], "comm"):
            if BROWSER_PROCESSES[kind](proc_text(found[1], "cmdline")):
                refused.append(found[1])
                raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(Path, "iterdir", refuse)
    with pytest.raises(AssertionError) as failure:
        browser_check(None)
    assert refused
    assert str(failure.value).startswith(f"assert ['{refused[0]} ")


@pytest.mark.parametrize(
    ("state", "exited"), [("R", False), ("S", False), ("D", False), ("Z", True)]
)
def test_a_process_name_cannot_fake_an_exit(monkeypatch, state, exited):
    monkeypatch.setattr(Path, "read_text", lambda _: f"7 (a) Z 1) {state} 1 7 7 0")
    assert has_exited(7) is exited


def test_an_unreadable_state_is_not_taken_as_an_exit(monkeypatch):
    def refused(path):
        raise PermissionError(path)

    monkeypatch.setattr(Path, "read_text", refused)
    with pytest.raises(PermissionError, match="/proc/7/stat"):
        has_exited(7)
