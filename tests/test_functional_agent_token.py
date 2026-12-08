import json
import os
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from mlc.agent.auth import MIN_TOKEN_LENGTH

REPO = Path(__file__).resolve().parents[1]
VERIFY = REPO / "verify" / "scripts" / "mlc-verify"
TAPE = (REPO / "scripts" / "progress" / "progress.tape").read_text()
NIGHTLY = yaml.safe_load((REPO / ".github" / "workflows" / "nightly-hil.yml").read_text())


def verify(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed argv to the repo's own helper
        [str(VERIFY), *args],
        cwd=REPO,
        env={**os.environ, "MLC_VERIFY_ROOT": str(root)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def status(url: str, headers: dict) -> int:
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - local agent
    try:
        with urllib.request.urlopen(request, timeout=3) as resp:  # noqa: S310 - local agent
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.fixture
def short_root():
    root = Path(tempfile.mkdtemp(prefix="mlcv-", dir="/tmp"))  # noqa: S108 - ipc:// socket paths must stay under 108 bytes, xdist tmp_path is too deep
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def launched(short_root):
    root = short_root / "verify-root"
    started = verify(root, "launch", "hunt")
    try:
        assert started.returncode == 0, started.stderr
        yield root, started
    finally:
        verify(root, "cleanup")


def test_mlc_verify_makes_a_private_throwaway_token_and_sends_it(launched):
    root, started = launched
    run = (root / "current").resolve()
    meta = json.loads((run / "run.json").read_text())
    token = (run / "token").read_text()
    assert len(token) >= MIN_TOKEN_LENGTH
    assert stat.S_IMODE((run / "token").stat().st_mode) == 0o600
    assert token not in started.stdout + started.stderr
    assert token not in (run / "run.json").read_text()

    fetched = verify(root, "http", "/state", "ft-token-state")
    assert fetched.returncode == 0, fetched.stderr
    assert json.JSONDecoder().raw_decode(fetched.stdout)[0]["snapshot"]["bot"]["live_mode"] is False
    assert token not in fetched.stdout + fetched.stderr

    base = f"http://127.0.0.1:{meta['port']}"
    assert status(f"{base}/state", {}) == 401
    assert status(f"{base}/state", {"Authorization": "Bearer " + "z" * len(token)}) == 401
    assert status(f"{base}/state", {"Authorization": f"Bearer {token}"}) == 200
    assert status(f"{base}/health", {}) == 200
    assert verify(root, "doctor").returncode == 0
    assert all(token not in log.read_text() for log in run.glob("*.log"))


def test_two_launches_get_different_tokens(short_root):
    tokens = []
    for name in ("a", "b"):
        root = short_root / name
        started = verify(root, "launch", "hunt")
        try:
            assert started.returncode == 0, started.stderr
            tokens.append(((root / "current").resolve() / "token").read_text())
        finally:
            verify(root, "cleanup")
    assert tokens[0] != tokens[1]


def test_progress_tape_sends_the_run_token_on_every_curl():
    curls = [line for line in TAPE.splitlines() if "curl" in line and "/state" in line]
    assert curls
    assert all('-H "$AUTH"' in line for line in curls)
    assert "Bearer $(cat /tmp/mlc-verify/current/token)" in TAPE


def test_nightly_hil_masks_a_fresh_token_before_the_agent_starts():
    steps = NIGHTLY["jobs"]["hil"]["steps"]
    names = [s.get("name", "") for s in steps]
    token_at = names.index("Generate a throwaway agent token")
    assert token_at < names.index("Start agent on 127.0.0.1")
    script = steps[token_at]["run"]
    assert script.index("::add-mask::") < script.index("GITHUB_ENV")
    assert "openssl rand" in script
    assert "MLC_TOKEN" not in json.dumps(NIGHTLY.get("env", {}))
    for step in steps:
        run = step.get("run", "")
        assert "echo $MLC_TOKEN" not in run and 'echo "$MLC_TOKEN"' not in run
