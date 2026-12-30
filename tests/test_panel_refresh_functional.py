import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from own_port import require_owner_proof, start_on_own_port

ROOT = Path(__file__).parents[1]
SHELL = shutil.which("powershell") or shutil.which("pwsh")
WRITER = """
$state = Join-Path $env:LOCALAPPDATA "moonlight-control"
Add-Content (Join-Path $state "runs.txt") "run"
while (-not (Test-Path (Join-Path $state "finish"))) { Start-Sleep -Milliseconds 100 }
"""


def request(url, method="GET", timeout=10):
    req = urllib.request.Request(url, method=method)  # noqa: S310 - loopback test server
    with urllib.request.urlopen(req, timeout=timeout) as reply:  # noqa: S310 - loopback test server
        return reply.status, reply.read()


def wait_until(check, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.1)
    pytest.fail("condition not met in time")


@pytest.fixture
def refresh_limit():
    return 300


@pytest.fixture
def panel(tmp_path, refresh_limit):
    if SHELL is None:
        pytest.skip("PowerShell is not installed")
    require_owner_proof()
    scripts = tmp_path / "agent scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts" / "agents" / "serve-panel.ps1", scripts)
    (scripts / "write-panel.ps1").write_text(WRITER)
    state = tmp_path / "moonlight-control"
    state.mkdir()
    (state / "status.json").write_text("{}")
    log = tmp_path / "panel.log"

    def launch(port):
        with log.open("w") as sink:
            return subprocess.Popen(  # noqa: S603 - fixed argv, repo script
                [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
                + [str(scripts / "serve-panel.ps1"), "-Port", str(port)]
                + ["-RefreshLimitSeconds", str(refresh_limit)],
                env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
                stdout=sink,
                stderr=subprocess.STDOUT,
            )

    server, port = start_on_own_port(launch, log)
    url = f"http://127.0.0.1:{port}"

    def up():
        try:
            return request(url + "/status.json")[0] == 200
        except (urllib.error.URLError, OSError):
            return False

    try:
        wait_until(up)
        yield url, state
    finally:
        (state / "finish").touch()
        server.kill()
        server.wait()


def test_panel_answers_while_refreshes_share_one_run(panel):
    url, state = panel
    runs = state / "runs.txt"
    with ThreadPoolExecutor(2) as pool:
        try:
            clicks = [pool.submit(request, url + "/refresh", "POST", 60) for _ in range(2)]
            wait_until(runs.exists)
            assert request(url + "/status.json") == (200, b"{}")
            assert not any(click.done() for click in clicks)
        finally:
            (state / "finish").touch()
        assert [click.result() for click in clicks] == [(200, b"ok")] * 2
    assert len(runs.read_text().split()) == 1
    assert request(url + "/refresh", "POST", 60) == (200, b"ok")
    assert len(runs.read_text().split()) == 2


@pytest.mark.parametrize("refresh_limit", [5])
def test_stuck_refresh_is_stopped_and_the_next_click_works(panel):
    url, state = panel
    with pytest.raises(urllib.error.HTTPError) as failed:
        request(url + "/refresh", "POST", 60)
    assert failed.value.code == 500
    (state / "finish").touch()
    assert request(url + "/refresh", "POST", 60) == (200, b"ok")
    assert len((state / "runs.txt").read_text().split()) == 2
