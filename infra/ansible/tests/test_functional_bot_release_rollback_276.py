import getpass
import json
import shutil
import subprocess
import sys

import pytest
from test_bot_release_rollback import ANSIBLE, BIN, Laptop, make_repo, output, sha


@pytest.fixture
def laptop(tmp_path) -> Laptop:
    return Laptop(tmp_path)


def play_cli(laptop: Laptop, *pairs: str, **extra) -> subprocess.CompletedProcess:
    values = {
        "target": "localhost",
        "ansible_become": False,
        "ansible_python_interpreter": sys.executable,
        "bot_release_user": getpass.getuser(),
        "bot_release_home": str(laptop.home),
        "bot_release_runtime_dir": str(laptop.tmp / "run"),
        **extra,
    }
    argv = [
        str(BIN / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
        "-e",
        json.dumps(values),
    ]
    for pair in pairs:
        argv += ["-e", pair]
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [*argv, "bot_release.yml"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        env=laptop.env,
    )


def two_releases(laptop: Laptop) -> None:
    laptop.link.symlink_to(laptop.built(sha("a")))
    laptop.built(sha("b"))
    (laptop.root / "previous").write_text(sha("b") + "\n")


def test_the_documented_command_line_string_true_rolls_back(laptop):
    two_releases(laptop)
    done = play_cli(laptop, "bot_release_rollback=true")
    assert done.returncode == 0, output(done)
    assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("a") + "\n")
    assert laptop.systemctl()[0] == f"stop moonlight-bot {laptop.root / sha('a')}"


def test_the_command_line_string_false_does_not_roll_back(laptop):
    two_releases(laptop)
    before = laptop.state()
    done = play_cli(laptop, "bot_release_rollback=false")
    assert done.returncode != 0
    assert "bot_release_ref must be a tag" in output(done)
    assert laptop.state() == before


def test_rollback_without_a_running_user_manager_relinks_without_systemctl(laptop):
    two_releases(laptop)
    (laptop.tmp / "run" / "systemd" / "private").unlink()
    done = laptop.rollback()
    assert done.returncode == 0, output(done)
    assert laptop.state() == (str(laptop.root / sha("b")), sha("a") + "\n", [])


def test_previous_with_windows_line_ending_still_rolls_back(laptop):
    two_releases(laptop)
    (laptop.root / "previous").write_text(sha("b") + "\r\n")
    done = laptop.rollback()
    assert done.returncode == 0, output(done)
    assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("a") + "\n")


def test_a_failed_relink_leaves_the_link_on_the_old_release_and_the_bot_stopped(laptop):
    two_releases(laptop)
    stuck = laptop.home / ".Moonlight.new"
    stuck.mkdir()
    (stuck / "keep").touch()
    done = laptop.rollback()
    assert done.returncode != 0
    assert laptop.state()[0] == str(laptop.root / sha("a"))
    calls = laptop.systemctl()
    assert calls[0] == f"stop moonlight-bot {laptop.root / sha('a')}"
    assert not any(c.startswith(("start", "restart", "enable")) for c in calls)


def test_deploy_after_a_rollback_returns_to_the_release_and_keeps_both(laptop):
    bare, (v1, v2) = make_repo(laptop.tmp)
    for ref in ("v1", "v2"):
        done = laptop.play(bot_release_repo=str(bare), bot_release_ref=ref)
        assert done.returncode == 0, output(done)
    back = laptop.rollback()
    assert back.returncode == 0, output(back)
    assert laptop.state()[:2] == (str(laptop.root / v1), f"{v2}\n")

    again = laptop.play(bot_release_repo=str(bare), bot_release_ref="v2")
    assert again.returncode == 0, output(again)
    assert laptop.state()[:2] == (str(laptop.root / v2), f"{v1}\n")
    assert sorted(p.name for p in laptop.root.iterdir()) == sorted([v1, v2, "previous"])
    calls = laptop.systemctl()
    assert calls[-2:] == [
        f"stop moonlight-bot {laptop.root / v1}",
        f"is-active moonlight-bot {laptop.root / v1}",
    ]
    assert not any(c.startswith(("start", "restart", "enable")) for c in calls)


def test_a_rollback_retried_after_a_failed_relink_still_reaches_previous(laptop):
    two_releases(laptop)
    stuck = laptop.home / ".Moonlight.new"
    stuck.mkdir()
    (stuck / "keep").touch()
    assert laptop.rollback().returncode != 0
    assert laptop.state()[0] == str(laptop.root / sha("a"))
    shutil.rmtree(stuck)
    retry = laptop.rollback()
    assert retry.returncode == 0, output(retry)
    assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("a") + "\n")


def test_a_failed_previous_write_after_the_relink_leaves_a_safe_state_and_a_retry_changes_nothing(
    laptop,
):
    two_releases(laptop)
    laptop.root.chmod(0o555)
    try:
        done = laptop.rollback()
        assert done.returncode != 0
        assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("b") + "\n")
        retry = laptop.rollback()
    finally:
        laptop.root.chmod(0o755)
    assert retry.returncode != 0
    assert "not a sha other than the current release" in output(retry)
    assert laptop.state()[:2] == (str(laptop.root / sha("b")), sha("b") + "\n")
    assert not any(c.startswith(("start", "restart", "enable")) for c in laptop.systemctl())


def test_rollback_with_a_running_user_manager_prints_no_warning(laptop):
    two_releases(laptop)
    done = laptop.rollback()
    assert done.returncode == 0, output(done)
    assert "WARNING" not in output(done)
    assert laptop.systemctl()[0] == f"stop moonlight-bot {laptop.root / sha('a')}"
