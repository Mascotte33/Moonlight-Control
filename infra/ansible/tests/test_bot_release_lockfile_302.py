import subprocess
from pathlib import Path

import yaml

ROLE = Path(__file__).resolve().parents[1] / "roles" / "bot_release"
BUILD = "Check out the release and sync its environment"
MOONLIGHT_PYPROJECT = """[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "moonlight"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["pyserial>=3.5"]
"""


def build_argv() -> list[str]:
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    task = next(t for t in tasks if t.get("name") == BUILD)
    return task["ansible.builtin.command"]["argv"][4:8]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "-c", "user.name=mlc", "-c", "user.email=mlc@localhost", *args],  # noqa: S607 - git on PATH
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def moonlight_repo(tmp_path: Path, with_lock: bool) -> tuple[Path, str]:
    repo = tmp_path / "moonlight"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "pyproject.toml").write_text(MOONLIGHT_PYPROJECT)
    (repo / "moonlight").mkdir()
    (repo / "moonlight" / "__init__.py").write_text("")
    if with_lock:
        (repo / "uv.lock").write_text("version = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release")
    return repo, git(repo, "rev-parse", "HEAD")


def fake_uv(tmp_path: Path) -> tuple[Path, Path]:
    calls = tmp_path / "uv-calls"
    uv = tmp_path / "uv"
    uv.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
    uv.chmod(0o755)
    return uv, calls


def build(tmp_path: Path, with_lock: bool) -> tuple[subprocess.CompletedProcess, Path, Path]:
    repo, sha = moonlight_repo(tmp_path, with_lock)
    uv, calls = fake_uv(tmp_path)
    release = tmp_path / "moonlight-releases" / sha
    release.parent.mkdir()
    done = subprocess.run(  # noqa: S603 - the role's own argv, no shell beyond it
        [*build_argv(), str(repo), str(release), sha, str(uv)],
        cwd="/",
        capture_output=True,
        text=True,
    )
    return done, release, calls


def test_a_ref_without_uv_lock_is_refused_before_uv_runs_and_leaves_no_release(tmp_path):
    done, release, calls = build(tmp_path, with_lock=False)
    assert done.returncode == 3, done.stderr
    assert "has no uv.lock" in done.stderr
    assert not release.exists()
    assert not calls.exists()


def test_a_ref_with_uv_lock_is_synced_frozen_and_marked_built(tmp_path):
    done, release, calls = build(tmp_path, with_lock=True)
    assert done.returncode == 0, done.stderr
    assert calls.read_text().split() == ["sync", "--frozen"]
    assert (release / ".git" / "mlc-release-ok").exists()
