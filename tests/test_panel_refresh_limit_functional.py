import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from own_port import closed_port
from test_panel_refresh_failures_functional import status_of
from test_panel_refresh_functional import (  # noqa: F401 - fixtures
    ROOT,
    SHELL,
    panel,
    refresh_limit,
    request,
)

CHILD = """
for ($i = 0; $i -lt 600; $i++) {
    Add-Content (Join-Path $env:LOCALAPPDATA "moonlight-control/beat.txt") "x"
    Start-Sleep -Milliseconds 100
}
"""
SPAWN = """
$shell = (Get-Process -Id $PID).Path
$script = Join-Path $PSScriptRoot "child.ps1"
$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
Start-Process $shell -ArgumentList $arguments -NoNewWindow -Wait
"""


@pytest.mark.parametrize("refresh_limit", [8])
def test_stuck_refresh_also_stops_the_processes_the_writer_started(panel, tmp_path):  # noqa: F811
    url, state = panel
    scripts = tmp_path / "agent scripts"
    (scripts / "child.ps1").write_text(CHILD)
    (scripts / "write-panel.ps1").write_text(SPAWN)
    assert status_of(url + "/refresh", "POST", 60) == 500
    beat = state / "beat.txt"
    assert beat.exists()
    size = beat.stat().st_size
    time.sleep(2)
    assert beat.stat().st_size == size


def test_writer_exit_code_is_reported_as_failure(panel, tmp_path):  # noqa: F811
    url, _ = panel
    (tmp_path / "agent scripts" / "write-panel.ps1").write_text("exit 3\n")
    assert status_of(url + "/refresh", "POST", 60) == 500
    assert request(url + "/status.json") == (200, b"{}")


@pytest.mark.parametrize("limit", ["nan", "inf", "0", "-1", "0.4", "86401"])
def test_invalid_refresh_limit_stops_the_server_before_it_serves(tmp_path: Path, limit):
    if SHELL is None:
        pytest.skip("PowerShell is not installed")
    shutil.copy(ROOT / "scripts" / "agents" / "serve-panel.ps1", tmp_path)
    with closed_port() as port:
        server = subprocess.Popen(  # noqa: S603 - fixed argv, repo script
            [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
            + [str(tmp_path / "serve-panel.ps1"), "-Port", str(port)]
            + ["-RefreshLimitSeconds", limit],
            env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            output, _ = server.communicate(timeout=20)
            assert server.returncode != 0
            assert "RefreshLimitSeconds" in output
        except subprocess.TimeoutExpired:
            pytest.fail(f"server started and kept running with -RefreshLimitSeconds {limit}")
        finally:
            server.kill()
            server.wait(10)


@pytest.mark.parametrize("refresh_limit", [1, 86400])
def test_boundary_refresh_limits_are_accepted(panel, refresh_limit):  # noqa: F811
    url, state = panel
    assert request(url + "/status.json") == (200, b"{}")
    if refresh_limit > 1:
        (state / "finish").touch()
        assert request(url + "/refresh", "POST", 60) == (200, b"ok")
    else:
        assert status_of(url + "/refresh", "POST", 60) == 500
