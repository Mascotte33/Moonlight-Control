import getpass
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "bot_release"
BIN = Path(sys.executable).parent
UV = shutil.which("uv")
FAKE_RUNUSER = """#!/bin/sh
while [ "$1" != "--" ]; do shift; done
shift
exec "$@"
"""
FAKE_SYSTEMCTL = """#!/bin/sh
[ "$1" = --user ] || exit 0
echo "$2 $3 $(readlink "$MLC_TEST_LINK")" >> "$MLC_TEST_SYSTEMCTL_LOG"
if [ "$2" = is-active ]; then echo inactive; exit 3; fi
"""
PYPROJECT = """[project]
name = "moonlight-fake"
version = "{version}"
requires-python = ">=3.12"
dependencies = []
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "-c", "user.name=mlc", "-c", "user.email=mlc@localhost", *args],  # noqa: S607 - git on PATH
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


class Laptop:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        self.root = self.home / "moonlight-releases"
        self.link = self.home / "Moonlight"
        self.log = tmp / "systemctl.log"
        self.home.mkdir()
        bindir = tmp / "bin"
        bindir.mkdir()
        for name, script in (("runuser", FAKE_RUNUSER), ("systemctl", FAKE_SYSTEMCTL)):
            (bindir / name).write_text(script)
            (bindir / name).chmod(0o755)
        (tmp / "run" / "systemd").mkdir(parents=True)
        (tmp / "run" / "systemd" / "private").touch()
        self.env = {
            **os.environ,
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "MLC_TEST_LINK": str(self.link),
            "MLC_TEST_SYSTEMCTL_LOG": str(self.log),
            "ANSIBLE_LOCALHOST_WARNING": "False",
        }

    def play(self, **extra) -> subprocess.CompletedProcess:
        values = {
            "target": "localhost",
            "ansible_become": False,
            "ansible_python_interpreter": sys.executable,
            "bot_release_user": getpass.getuser(),
            "bot_release_home": str(self.home),
            "bot_release_runtime_dir": str(self.tmp / "run"),
            "bot_release_uv": UV,
            **extra,
        }
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            [
                str(BIN / "ansible-playbook"),
                "-i",
                "localhost,",
                "-c",
                "local",
                "-e",
                json.dumps(values),
                "bot_release.yml",
            ],
            cwd=ANSIBLE,
            capture_output=True,
            text=True,
            env=self.env,
        )

    def rollback(self, **extra) -> subprocess.CompletedProcess:
        return self.play(bot_release_rollback=True, **extra)

    def built(self, sha: str) -> Path:
        ok = self.root / sha / ".git" / "mlc-release-ok"
        ok.parent.mkdir(parents=True)
        ok.touch()
        return self.root / sha

    def systemctl(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def state(self) -> tuple:
        previous = self.root / "previous"
        return (
            os.readlink(self.link) if self.link.is_symlink() else None,
            previous.read_text() if previous.exists() else None,
            self.systemctl(),
        )


@pytest.fixture
def laptop(tmp_path) -> Laptop:
    return Laptop(tmp_path)


def make_repo(work: Path) -> tuple[Path, list[str]]:
    src = work / "src"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    shas = []
    for version in ("1", "2"):
        (src / "pyproject.toml").write_text(PYPROJECT.format(version=version))
        subprocess.run([UV, "lock", "--quiet", "--offline"], cwd=src, check=True)  # noqa: S603 - fixed argv
        git(src, "add", "pyproject.toml", "uv.lock")
        git(src, "commit", "-q", "-m", f"v{version}")
        git(src, "tag", f"v{version}")
        shas.append(git(src, "rev-parse", "HEAD"))
    git(work, "clone", "-q", "--bare", str(src), "bare.git")
    return work / "bare.git", shas


def sha(c: str) -> str:
    return c * 40


def output(done: subprocess.CompletedProcess) -> str:
    return done.stdout + done.stderr


def test_rollback_is_off_by_default_and_runs_before_the_ref_guard():
    assert (
        yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())["bot_release_rollback"]
        is False
    )
    first = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())[0]
    assert first["ansible.builtin.include_tasks"] == "rollback.yml"
    assert first["when"] == "bot_release_rollback | bool"


def test_deploy_rollback_and_rollback_again_ends_on_the_deployed_release(laptop):
    bare, (v1, v2) = make_repo(laptop.tmp)
    for ref in ("v1", "v2"):
        done = laptop.play(bot_release_repo=str(bare), bot_release_ref=ref)
        assert done.returncode == 0, output(done)
    assert laptop.state()[:2] == (str(laptop.root / v2), f"{v1}\n")
    stops_after_deploy = len(laptop.systemctl())

    back = laptop.rollback()
    assert back.returncode == 0, output(back)
    link, previous, calls = laptop.state()
    assert (link, previous) == (str(laptop.root / v1), f"{v2}\n")
    assert calls[stops_after_deploy:] == [
        f"stop moonlight-bot {laptop.root / v2}",
        f"is-active moonlight-bot {laptop.root / v2}",
    ]
    assert (laptop.root / v1 / ".venv").is_dir()

    again = laptop.rollback()
    assert again.returncode == 0, output(again)
    link, previous, calls = laptop.state()
    assert (link, previous) == (str(laptop.root / v2), f"{v1}\n")
    assert calls[stops_after_deploy + 2 :] == [
        f"stop moonlight-bot {laptop.root / v1}",
        f"is-active moonlight-bot {laptop.root / v1}",
    ]
    assert not any(c.startswith(("start", "restart", "enable")) for c in calls)
    assert not (laptop.home / ".Moonlight.new").exists()
    assert sorted(p.name for p in laptop.root.iterdir()) == sorted([v1, v2, "previous"])


def test_rollback_without_a_previous_file_fails_before_any_change(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    before = laptop.state()
    done = laptop.rollback()
    assert done.returncode != 0
    assert "no previous release" in output(done)
    assert laptop.state() == before
    assert laptop.systemctl() == []


def test_rollback_to_a_missing_release_dir_fails_before_any_change(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    before = laptop.state()
    done = laptop.rollback()
    assert done.returncode != 0
    assert f"previous release dir {laptop.root / sha('b')} is missing" in output(done)
    assert laptop.state() == before
    assert laptop.systemctl() == []


def test_rollback_to_an_unbuilt_release_dir_fails_before_any_change(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    (laptop.root / sha("b") / ".git").mkdir(parents=True)
    (laptop.root / "previous").write_text(sha("b") + "\n")
    before = laptop.state()
    done = laptop.rollback()
    assert done.returncode != 0
    assert "missing or was never built" in output(done)
    assert laptop.state() == before


@pytest.mark.parametrize("content", ["", "nope\n", "../../etc\n", sha("a") + "\n"])
def test_rollback_to_a_previous_that_is_not_another_sha_fails_before_any_change(laptop, content):
    laptop.link.symlink_to(laptop.built(sha("a")))
    (laptop.root / "previous").write_text(content)
    before = laptop.state()
    done = laptop.rollback()
    assert done.returncode != 0
    assert "not a sha other than the current release" in output(done)
    assert laptop.state() == before
    assert laptop.systemctl() == []


@pytest.mark.parametrize("shape", ["missing", "directory", "outside the releases", "dangling name"])
def test_rollback_from_a_moonlight_path_that_is_not_a_release_link_fails_before_any_change(
    laptop, shape
):
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    if shape == "directory":
        laptop.link.mkdir()
    elif shape == "outside the releases":
        laptop.link.symlink_to(laptop.tmp)
    elif shape == "dangling name":
        laptop.link.symlink_to(laptop.root / "not-a-sha")
    done = laptop.rollback()
    assert done.returncode != 0
    assert "nothing to roll back from" in output(done)
    assert (laptop.root / "previous").read_text() == sha("b") + "\n"
    assert laptop.systemctl() == []
    assert laptop.link.is_dir() == (shape in ("directory", "outside the releases"))


def test_rollback_with_a_ref_is_refused_before_any_change(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    before = laptop.state()
    done = laptop.rollback(bot_release_ref="v1")
    assert done.returncode != 0
    assert "drop bot_release_ref" in output(done)
    assert laptop.state() == before


def test_rollback_fails_when_the_bot_is_still_running_after_the_stop(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    (laptop.tmp / "bin" / "systemctl").write_text(
        FAKE_SYSTEMCTL.replace("echo inactive; exit 3", "echo active; exit 0")
    )
    done = laptop.rollback()
    assert done.returncode != 0
    assert laptop.state()[:2] == (str(laptop.root / sha("a")), sha("b") + "\n")


def test_rollback_with_a_stop_error_switches_nothing(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    (laptop.tmp / "bin" / "systemctl").write_text(FAKE_SYSTEMCTL + "exit 1\n")
    done = laptop.rollback()
    assert done.returncode != 0
    assert laptop.state()[:2] == (str(laptop.root / sha("a")), sha("b") + "\n")


def test_previous_is_written_only_after_the_relink():
    names = [t["name"] for t in yaml.safe_load((ROLE / "tasks" / "rollback.yml").read_text())]
    assert names.index("Point the Moonlight symlink back at the previous release atomically") < (
        names.index("Record the replaced release as previous")
    )


def test_a_failed_relink_keeps_previous_so_a_retry_rolls_back(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    stuck = laptop.home / ".Moonlight.new"
    stuck.mkdir()
    (stuck / "keep").touch()
    assert laptop.rollback().returncode != 0
    assert laptop.state()[:2] == (str(laptop.root / sha("a")), sha("b") + "\n")
    shutil.rmtree(stuck)
    retry = laptop.rollback()
    assert retry.returncode == 0, output(retry)
    assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("a") + "\n")


def test_rollback_without_a_user_manager_warns_that_nothing_was_stopped(laptop):
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")
    (laptop.tmp / "run" / "systemd" / "private").unlink()
    done = laptop.rollback()
    assert done.returncode == 0, output(done)
    assert "moonlight-bot was not stopped and no X was sent" in output(done)
    assert laptop.systemctl() == []
