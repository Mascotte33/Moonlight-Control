import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts" / "agents" / "lead-gate.ps1"
RUN_LEAD = ROOT / "scripts" / "agents" / "run-lead.ps1"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    (bin_dir / "gh").write_text(f'#!/bin/bash\ncat "{data}/$1.txt"\n')
    (bin_dir / "wsl.exe").write_text(f'#!/bin/bash\ncat "{data}/builders.txt"\n')
    (bin_dir / "claude").write_text(f'#!/bin/bash\necho ran >> "{tmp_path}/claude-ran"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    for name, text in (("issue", "i1"), ("pr", "p1"), ("builders", "")):
        (data / f"{name}.txt").write_text(text)
    local = tmp_path / "local"
    local.mkdir()
    e = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", LOCALAPPDATA=str(local))
    e["_data"] = str(data)
    return e, local, data, tmp_path


def run(script, env, *args):
    return subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def last(result):
    return result.stdout.strip().splitlines()[-1]


def test_first_check_is_changed_then_unchanged_after_save(env):
    e, local, _, _ = env
    assert last(run(GATE, e, "check")) == "CHANGED"
    assert last(run(GATE, e, "save")) == "SAVED"
    assert last(run(GATE, e, "check")) == "UNCHANGED"


@pytest.mark.parametrize("name", ["issue", "pr", "builders"])
def test_any_input_change_flips_to_changed(env, name):
    e, _, data, _ = env
    run(GATE, e, "save")
    (data / f"{name}.txt").write_text("issue #7\n" if name == "builders" else "changed")
    assert last(run(GATE, e, "check")) == "CHANGED"


def test_stale_seen_file_forces_heartbeat_changed(env):
    e, local, _, _ = env
    state = local / "moonlight-control"
    run(GATE, e, "save")
    seen = state / "lead-seen.txt"
    old = time.time() - 25 * 3600
    os.utime(seen, (old, old))
    assert last(run(GATE, e, "check")) == "CHANGED"


def test_alive_file_written_only_with_chat_switch(env):
    e, local, _, _ = env
    alive = local / "moonlight-control" / "lead-chat-alive.txt"
    run(GATE, e, "check")
    run(GATE, e, "save")
    assert not alive.exists()
    run(GATE, e, "check", "-Chat")
    assert alive.exists()
    assert alive.read_text().strip()


def test_invalid_mode_rejected(env):
    e, _, _, _ = env
    result = run(GATE, e, "bogus")
    assert result.returncode != 0
    assert not (env[1] / "moonlight-control" / "lead-seen.txt").exists()


def test_run_lead_skips_when_chat_alive(env):
    e, local, _, tmp = env
    run(GATE, e, "check", "-Chat")
    result = run(RUN_LEAD, e)
    assert result.returncode == 0
    assert not (tmp / "claude-ran").exists()
    assert not (local / "moonlight-control" / "lead.lock").exists()


def test_run_lead_skips_when_unchanged_and_chat_stale(env):
    e, local, _, tmp = env
    state = local / "moonlight-control"
    run(GATE, e, "save")
    alive = state / "lead-chat-alive.txt"
    alive.write_text("x")
    old = time.time() - 16 * 60
    os.utime(alive, (old, old))
    assert run(RUN_LEAD, e).returncode == 0
    assert not (tmp / "claude-ran").exists()


def test_run_lead_runs_when_changed_and_chat_stale(env):
    e, local, _, tmp = env
    state = local / "moonlight-control"
    state.mkdir(exist_ok=True)
    alive = state / "lead-chat-alive.txt"
    alive.write_text("x")
    old = time.time() - 16 * 60
    os.utime(alive, (old, old))
    run(RUN_LEAD, e)
    assert (tmp / "claude-ran").exists()
    assert not (state / "lead.lock").exists()
