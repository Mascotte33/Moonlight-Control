import json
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

ISSUE = [{"number": 13, "updatedAt": "2026-11-24T10:00:00Z", "labels": [{"name": "agent-ready"}]}]
PR = [
    {
        "number": 15,
        "updatedAt": "2026-11-24T10:00:00Z",
        "headRefOid": "401c031abc",
        "isDraft": False,
    }
]


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    (bin_dir / "gh").write_text(f'#!/bin/bash\ncat "{data}/$1.txt"\n')
    (bin_dir / "wsl.exe").write_text(f'#!/bin/bash\ncat "{data}/builders.txt"\n')
    (bin_dir / "claude").write_text(f'#!/bin/bash\necho "$2" >> "{tmp_path}/claude-ran"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    (data / "issue.txt").write_text(json.dumps(ISSUE))
    (data / "pr.txt").write_text(json.dumps(PR))
    (data / "builders.txt").write_text("")
    local = tmp_path / "local"
    local.mkdir()
    e = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", LOCALAPPDATA=str(local))
    return e, local, data, tmp_path


def run(script, env, *args):
    return subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def lines(result):
    return result.stdout.strip().splitlines()


def test_first_check_is_changed_then_unchanged_after_save(env):
    e, _, _, _ = env
    assert lines(run(GATE, e, "check"))[0] == "CHANGED"
    assert lines(run(GATE, e, "save"))[-1] == "SAVED"
    assert lines(run(GATE, e, "check")) == ["UNCHANGED"]


def test_pr_update_is_listed_as_new_and_gone(env):
    e, _, data, _ = env
    run(GATE, e, "save")
    (data / "pr.txt").write_text(json.dumps([dict(PR[0], headRefOid="59a36fdzzz")]))
    out = lines(run(GATE, e, "check"))
    assert out[0] == "CHANGED"
    assert any(x.startswith("new: PR #15") and "head 59a36fd" in x for x in out)
    assert any(x.startswith("gone: PR #15") and "head 401c031" in x for x in out)


def test_issue_label_change_is_listed(env):
    e, _, data, _ = env
    run(GATE, e, "save")
    (data / "issue.txt").write_text(json.dumps([dict(ISSUE[0], labels=[{"name": "in-progress"}])]))
    out = lines(run(GATE, e, "check"))
    assert out[0] == "CHANGED"
    assert any(x.startswith("new: issue #13") and "in-progress" in x for x in out)


def test_builder_finishing_is_listed_as_gone(env):
    e, _, data, _ = env
    (data / "builders.txt").write_text("builder running for issue #7\n")
    run(GATE, e, "save")
    (data / "builders.txt").write_text("")
    assert lines(run(GATE, e, "check")) == ["CHANGED", "gone: builder running for issue #7"]


def test_stale_seen_file_forces_changed(env):
    e, local, _, _ = env
    run(GATE, e, "save")
    seen = local / "moonlight-control" / "lead-seen.txt"
    old = time.time() - 25 * 3600
    os.utime(seen, (old, old))
    assert lines(run(GATE, e, "check"))[0] == "CHANGED"


def test_invalid_mode_rejected(env):
    e, local, _, _ = env
    result = run(GATE, e, "bogus")
    assert result.returncode != 0
    assert not (local / "moonlight-control" / "lead-seen.txt").exists()


def test_run_lead_skips_when_unchanged(env):
    e, _, _, tmp = env
    run(GATE, e, "save")
    assert run(RUN_LEAD, e).returncode == 0
    assert not (tmp / "claude-ran").exists()


def test_run_lead_passes_changes_to_lead_and_saves(env):
    e, local, data, tmp = env
    run(GATE, e, "save")
    (data / "builders.txt").write_text("builder running for issue #7\n")
    run(RUN_LEAD, e)
    assert "new: builder running for issue #7" in (tmp / "claude-ran").read_text()
    assert not (local / "moonlight-control" / "lead.lock").exists()
    assert lines(run(GATE, e, "check")) == ["UNCHANGED"]
