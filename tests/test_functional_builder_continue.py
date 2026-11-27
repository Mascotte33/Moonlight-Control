import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "agents" / "start-builder.ps1"

pwsh = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(pwsh is None, reason="pwsh not installed")

HARNESS = """
param($Issue, $Script)
function gh { '{"labels":[]}' }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle)
    Set-Content -Path $env:CAPTURE -Value $ArgumentList[-1]
}
& $Script -Issue $Issue
"""


def render(tmp_path, issue):
    harness = tmp_path / "h.ps1"
    harness.write_text(HARNESS)
    capture = tmp_path / "cmd.txt"
    subprocess.run(  # noqa: S603 - fixed args, test harness
        [pwsh, "-NoProfile", "-File", str(harness), str(issue), str(SCRIPT)],
        env={**os.environ, "CAPTURE": str(capture)},
        check=True,
    )
    return capture.read_text().strip().strip('"')


def run_bash(tmp_path, issue, with_session):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {
        "git": "exit 0",
        "claude": f'echo "CLAUDE $*" >> {tmp_path}/claude.txt',
    }.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    (home / f"mlc-builder-{issue}").mkdir()
    if with_session:
        d = home / ".claude" / "projects" / f"-root-mlc-builder-{issue}"
        d.mkdir(parents=True)
        (d / "s.jsonl").write_text("{}")
    cmd = render(tmp_path, issue)
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=True,
    )
    return (tmp_path / "claude.txt").read_text(), (home / f"mlc-builder-{issue}.log").read_text()


def test_restart_with_existing_session_continues(tmp_path):
    invoked, log = run_bash(tmp_path, 7, True)
    assert "--continue" in invoked
    assert "--continue" in log.splitlines()[0]


def test_first_start_has_no_continue(tmp_path):
    invoked, log = run_bash(tmp_path, 8, False)
    assert "--continue" not in invoked
    assert "--continue" not in log


def test_continue_still_passes_agent_and_safety_flags(tmp_path):
    invoked, _ = run_bash(tmp_path, 9, True)
    flags = ("--agent builder", "--max-turns 60", "--permission-mode acceptEdits", "--allowedTools")
    for flag in flags:
        assert flag in invoked


def run_failing(tmp_path, issue, git_body, make_worktree):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {
        "git": git_body,
        "claude": f'echo "CLAUDE $*" >> {tmp_path}/claude.txt',
    }.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    if make_worktree:
        (home / f"mlc-builder-{issue}").mkdir()
    cmd = render(tmp_path, issue)
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=False,
    )
    return result.returncode, (tmp_path / "claude.txt").exists()


def test_failed_fetch_never_starts_claude(tmp_path):
    code, started = run_failing(tmp_path, 10, "exit 1", True)
    assert code != 0
    assert not started


def test_missing_worktree_never_starts_claude(tmp_path):
    code, started = run_failing(tmp_path, 11, "exit 0", False)
    assert code != 0
    assert not started


@pytest.mark.parametrize("claude_code", [0, 3])
def test_exit_file_and_exit_code_carry_the_builder_result(tmp_path, claude_code):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    (home / "mlc-builder-12").mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {"git": "exit 0", "claude": f"exit {claude_code}"}.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    cmd = render(tmp_path, 12).replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=False,
    )
    assert result.returncode == claude_code
    assert (home / "mlc-builder-12.exit").read_text().strip() == str(claude_code)


def test_failed_setup_still_writes_a_nonzero_exit_file(tmp_path):
    code, started = run_failing(tmp_path, 13, "exit 1", True)
    exit_file = tmp_path / "home" / "mlc-builder-13.exit"
    assert code != 0
    assert not started
    assert exit_file.read_text().strip() not in ("", "0")
