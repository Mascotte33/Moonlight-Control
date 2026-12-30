import re
import subprocess
import sys

import pytest
import test_agent_auth_cli
import test_agent_bind_cli
import test_hub_end_to_end
import test_panel_refresh_limit_functional as panel_limit
from test_panel_refresh_functional import ROOT, SHELL

AUTH_GUARD_CARRIES_ON = """
import sys
import mlc.agent.app as app
def broken(env):
    print("mlc-agent: MLC_TOKEN is not set", file=sys.stderr, flush=True)
    return "x" * 40
app.load_token = broken
app.main()
"""
BIND_GUARD_LOGS_AND_CARRIES_ON = """
import sys
import mlc.agent.app as app
def broken(value):
    print("refused", file=sys.stderr, flush=True)
    return "127.0.0.1"
app.allowed_bind_host = broken
app.main()
"""
HUB_BIND_GUARD = """
import mlc.hub.app as app
def broken(value):
    print("binds 127.0.0.1 only", file=sys.stderr, flush=True)
    return "127.0.0.1"
app.hub_bind_host = broken
"""
HUB_DUPLICATE_GUARD = """
import mlc.hub.app as app
def broken(env):
    print("the hub token must differ from the agent token", file=sys.stderr, flush=True)
    return "y" * 64
app.load_token = broken
"""


@pytest.fixture
def short_run(monkeypatch):
    real = subprocess.run

    def run(*args, **kwargs):
        return real(*args, **kwargs | {"timeout": 8})

    monkeypatch.setattr(subprocess, "run", run)


def test_token_refusal_test_catches_a_guard_that_carries_on(tmp_path, monkeypatch, short_run):
    broken = [sys.executable, "-c", AUTH_GUARD_CARRIES_ON]
    monkeypatch.setattr(test_agent_auth_cli, "AGENT", broken)
    with pytest.raises(subprocess.TimeoutExpired):
        test_agent_auth_cli.test_agent_refuses_to_start_without_a_long_token(tmp_path, "abc123")


def test_bind_refusal_test_catches_a_guard_that_carries_on(tmp_path, monkeypatch, short_run):
    broken = [sys.executable, "-c", BIND_GUARD_LOGS_AND_CARRIES_ON]
    monkeypatch.setattr(test_agent_bind_cli, "AGENT", broken)
    with pytest.raises(subprocess.TimeoutExpired):
        test_agent_bind_cli.test_agent_refuses_to_start_on_a_non_tailscale_bind(
            tmp_path, "192.168.1.10"
        )


def broken_hub(monkeypatch, directory, patch):
    wrapper = directory / "broken-hub"
    wrapper.write_text(f"#!{sys.executable}\nimport sys\n{patch}\napp.main()\n")
    wrapper.chmod(0o700)
    monkeypatch.setattr(test_hub_end_to_end, "script", lambda name: str(wrapper))


def test_hub_bind_refusal_test_catches_a_guard_that_carries_on(ipc_root, monkeypatch, short_run):
    broken_hub(monkeypatch, ipc_root, HUB_BIND_GUARD)
    with pytest.raises(subprocess.TimeoutExpired):
        test_hub_end_to_end.test_hub_refuses_to_start(
            ipc_root, {"MLC_HUB_BIND": "100.64.0.10"}, "binds 127.0.0.1 only"
        )


def test_hub_token_refusal_test_catches_a_guard_that_carries_on(ipc_root, monkeypatch, short_run):
    broken_hub(monkeypatch, ipc_root, HUB_DUPLICATE_GUARD)
    with pytest.raises(subprocess.TimeoutExpired):
        test_hub_end_to_end.test_hub_refuses_the_agent_token_as_hub_token(ipc_root)


@pytest.mark.skipif(SHELL is None, reason="PowerShell is not installed")
@pytest.mark.parametrize("limit", ["0", "86401"])
def test_panel_limit_test_catches_a_missing_range_check(tmp_path, monkeypatch, limit):
    source = (ROOT / "scripts" / "agents" / "serve-panel.ps1").read_text(encoding="utf-8-sig")
    broken, removed = re.subn(r"\[ValidateRange\([^\]]*\)\]\s*(?=\[[^\]]+\]\$Refresh)", "", source)
    assert removed == 1
    (tmp_path / "broken" / "scripts" / "agents").mkdir(parents=True)
    (tmp_path / "broken" / "scripts" / "agents" / "serve-panel.ps1").write_text(broken)
    (tmp_path / "run").mkdir()
    monkeypatch.setattr(panel_limit, "ROOT", tmp_path / "broken")
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        panel_limit.test_invalid_refresh_limit_stops_the_server_before_it_serves(
            tmp_path / "run", limit
        )
