import shutil
import subprocess
from pathlib import Path

import yaml

ROLE = Path(__file__).resolve().parents[1] / "roles" / "bot_release"
BUILD = "Check out the release and sync its environment"
MARKER = Path(".git") / "mlc-release-ok"
MOONLIGHT_PYPROJECT = """[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "moonlight"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["pyserial>=3.5"]
"""


def tasks() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())


def build_task() -> dict:
    return next(t for t in tasks() if t.get("name") == BUILD)


def build_argv() -> list[str]:
    return build_task()["ansible.builtin.command"]["argv"][4:8]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "-c", "user.name=mlc", "-c", "user.email=mlc@localhost", *args],  # noqa: S607 - git on PATH
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def moonlight_repo(root: Path) -> Path:
    repo = root / "moonlight"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "pyproject.toml").write_text(MOONLIGHT_PYPROJECT)
    (repo / "moonlight").mkdir()
    (repo / "moonlight" / "__init__.py").write_text("")
    return repo


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def script_uv(root: Path, body: str) -> tuple[Path, Path]:
    calls = root / "uv-calls"
    uv = root / "uv"
    uv.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n{body}')
    uv.chmod(0o755)
    return uv, calls


def run_build(repo: Path, release: Path, sha: str, uv: Path) -> subprocess.CompletedProcess:
    release.parent.mkdir(exist_ok=True)
    return subprocess.run(  # noqa: S603 - the role's own argv, no shell beyond it
        [*build_argv(), str(repo), str(release), sha, str(uv)],
        cwd="/",
        capture_output=True,
        text=True,
    )


def leftover_partial_release(release: Path) -> None:
    (release / ".git").mkdir(parents=True)
    (release / "half-synced").write_text("left by a failed build")
    (release / ".venv").mkdir()


def test_leftover_partial_release_is_rebuilt_from_scratch_when_the_ref_has_a_lock(tmp_path):
    repo = moonlight_repo(tmp_path)
    (repo / "uv.lock").write_text("version = 1\n")
    sha = commit(repo, "release")
    release = tmp_path / "moonlight-releases" / sha
    leftover_partial_release(release)
    uv, calls = script_uv(tmp_path, "")
    done = run_build(repo, release, sha, uv)
    assert done.returncode == 0, done.stderr
    assert not (release / "half-synced").exists()
    assert (release / MARKER).exists()
    assert git(release, "rev-parse", "HEAD") == sha
    assert calls.read_text().split() == ["sync", "--frozen"]


def test_leftover_partial_release_is_removed_when_the_ref_has_no_lock(tmp_path):
    repo = moonlight_repo(tmp_path)
    sha = commit(repo, "release without lock")
    release = tmp_path / "moonlight-releases" / sha
    leftover_partial_release(release)
    uv, calls = script_uv(tmp_path, "")
    done = run_build(repo, release, sha, uv)
    assert done.returncode == 3
    assert f"{sha} has no uv.lock" in done.stderr
    assert not release.exists()
    assert not calls.exists()


def test_failed_sync_leaves_no_marker_and_a_retry_succeeds(tmp_path):
    repo = moonlight_repo(tmp_path)
    (repo / "uv.lock").write_text("version = 1\n")
    sha = commit(repo, "release")
    release = tmp_path / "moonlight-releases" / sha
    (tmp_path / "broken").mkdir()
    broken, _ = script_uv(tmp_path / "broken", "exit 2\n")
    failed = run_build(repo, release, sha, broken)
    assert failed.returncode != 0
    assert not (release / MARKER).exists()
    working, calls = script_uv(tmp_path, "")
    retried = run_build(repo, release, sha, working)
    assert retried.returncode == 0, retried.stderr
    assert (release / MARKER).exists()
    assert calls.read_text().split() == ["sync", "--frozen"]


def test_refused_lockless_ref_does_not_block_the_next_commit_that_adds_the_lock(tmp_path):
    repo = moonlight_repo(tmp_path)
    old = commit(repo, "release without lock")
    uv, _ = script_uv(tmp_path, "")
    root = tmp_path / "moonlight-releases"
    assert run_build(repo, root / old, old, uv).returncode == 3
    (repo / "uv.lock").write_text("version = 1\n")
    new = commit(repo, "commit uv.lock")
    done = run_build(repo, root / new, new, uv)
    assert done.returncode == 0, done.stderr
    assert (root / new / MARKER).exists()
    assert sorted(p.name for p in root.iterdir()) == [new]


def test_uv_lock_that_is_a_directory_or_a_dangling_link_is_refused(tmp_path):
    for kind in ("directory", "dangling"):
        root = tmp_path / kind
        root.mkdir()
        repo = moonlight_repo(root)
        if kind == "directory":
            (repo / "uv.lock").mkdir()
            (repo / "uv.lock" / "keep").write_text("")
        else:
            (repo / "uv.lock").symlink_to("missing.lock")
        sha = commit(repo, kind)
        uv, calls = script_uv(root, "")
        release = root / "moonlight-releases" / sha
        done = run_build(repo, release, sha, uv)
        assert done.returncode == 3, (kind, done.stderr)
        assert not release.exists(), kind
        assert not calls.exists(), kind


def test_build_and_its_lock_check_run_before_the_bot_is_stopped_or_the_link_moves():
    names = [t.get("name") for t in tasks()]
    switch = next(i for i, t in enumerate(tasks()) if "block" in t)
    assert names.index(BUILD) < switch
    script = build_task()["ansible.builtin.command"]["argv"][6]
    assert (
        script.index("uv.lock")
        < script.index('"$4" sync --frozen')
        < script.index("mlc-release-ok")
    )
    assert build_task()["ansible.builtin.command"]["creates"].endswith("/.git/mlc-release-ok")


def test_real_uv_installs_the_locked_pins_of_a_moonlight_shaped_release(tmp_path):
    uv = shutil.which("uv")
    assert uv, "uv must be on PATH, as in CI"
    repo = moonlight_repo(tmp_path)
    subprocess.run([uv, "lock", "-q"], cwd=repo, check=True)  # noqa: S603 - fixed argv
    sha = commit(repo, "release with lock")
    release = tmp_path / "moonlight-releases" / sha
    done = run_build(repo, release, sha, Path(uv))
    assert done.returncode == 0, done.stderr
    assert (release / MARKER).exists()
    lock_text = (release / "uv.lock").read_text()
    pin = lock_text.split('name = "pyserial"\nversion = "')[1].split('"')[0]
    shown = subprocess.run(  # noqa: S603 - fixed argv
        [
            str(release / ".venv" / "bin" / "python"),
            "-c",
            "import serial, moonlight; print(serial.__version__)",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert shown == pin
