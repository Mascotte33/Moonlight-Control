import json
import os
import shutil
import subprocess

import pytest
from postman_helpers import (
    AGENTS,
    PWSH,
    pr,
    wsl_messages,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def test_running_builder_is_left_alone(stack):
    run, started, *_ = stack
    run([pr(checks="FAILURE")], running_txt="13\n")
    assert started() == []


def test_one_free_retry_after_crash_second_crash_climbs(stack):
    run, started, inbox, *_ = stack
    run([], exits_txt="13 1\n")
    assert started() == ["13 0"]
    run([], exits_txt="13 137\n")
    assert started() == ["13 0", "13 1"]
    run([], exits_txt="13 0\n")
    assert started() == ["13 0", "13 1"]
    assert inbox() == ["postman | issue #13 | STALLED | builder exited without a PR |"]


def test_builder_exit_with_its_pr_reaches_the_lead(stack):
    run, _, inbox, *_ = stack
    run([pr(checks=None, branch="claude/issue-13-retry")], exits_txt="13 0\n")
    assert inbox() == [
        "builder | issue #13 | READY | builder finished, PR #15 waits for CI and verdicts"
        " | https://example.test/pull/15"
    ]


def test_builder_exit_with_a_draft_pr_is_stalled(stack):
    run, _, inbox, *_ = stack
    p = pr(checks=None)
    p["isDraft"] = True
    run([p], exits_txt="13 0\n")
    assert inbox() == [
        "postman | issue #13 | STALLED | builder exited, PR #15 is still a draft"
        " | https://example.test/pull/15"
    ]


def test_builder_exit_during_github_outage_is_reported_later(stack):
    run, _, inbox, data, scripts, state, env = stack
    (data / "exits.txt").write_text("13 0\n")
    (data / "gh-down").write_text("")
    result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(scripts / "postman.ps1"), "-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 1
    (data / "gh-down").unlink()
    run([pr(checks=None)])
    run([pr(checks=None)])
    assert [m.split(" | ")[2] for m in inbox()] == ["READY"]


def test_exit_files_are_taken_before_a_builder_is_restarted(stack):
    run, started, _, data, *_ = stack
    (data / "restart-crashes").write_text("")
    run([], exits_txt="7 1\n")
    assert "mlc-builder-7.exit.taken" in (data / "removed.txt").read_text()
    assert (data / "exits.txt").read_text() == "7 1\n"
    run([])
    assert started() == ["7 0", "7 1"]


def test_failed_exit_file_removal_starts_nothing_and_keeps_state(stack):
    run, started, inbox, data, _, state, _ = stack
    run([])
    before = json.loads((state / "postman.json").read_text())
    (data / "rm-fail").write_text("")
    run([], code=1, exits_txt="7 1\n")
    assert started() == []
    assert json.loads((state / "postman.json").read_text())["issues"] == before["issues"]
    assert len(wsl_messages(inbox)) == 1


def run_read_exits(scripts, home):
    return subprocess.run(  # noqa: S603 - fixed argv, temporary HOME
        [shutil.which("bash"), str(scripts / "read-exits.sh")],
        env=dict(os.environ, HOME=str(home)),
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_exit_script_succeeds_with_no_exit_files(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    result = run_read_exits(scripts, home)
    assert result.returncode == 0
    assert result.stdout == ""


def test_exit_script_takes_files_aside_and_prints_codes(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    (home / "mlc-builder-7.exit").write_text("1\n")
    (home / "mlc-builder-9.exit.taken").write_text("0\n")
    result = run_read_exits(scripts, home)
    assert result.returncode == 0
    assert sorted(result.stdout.split("\n")[:-1]) == ["7 1", "9 0"]
    assert not (home / "mlc-builder-7.exit").exists()
    assert (home / "mlc-builder-7.exit.taken").exists()


def test_leftover_taken_file_does_not_swallow_a_new_exit_of_the_same_issue(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    (home / "mlc-builder-7.exit.taken").write_text("1\n")
    (home / "mlc-builder-7.exit").write_text("137\n")
    first = run_read_exits(scripts, home)
    assert first.returncode == 0
    assert first.stdout == "7 1\n"
    assert (home / "mlc-builder-7.exit").read_text() == "137\n"
    (home / "mlc-builder-7.exit.taken").unlink()
    second = run_read_exits(scripts, home)
    assert second.stdout == "7 137\n"


def test_exit_files_are_removed_only_after_state_is_saved(stack):
    run, started, _, data, _, state, _ = stack
    run([], exits_txt="7 0\n")
    assert "mlc-builder-7.exit.taken" in (data / "removed.txt").read_text()
    assert json.loads((state / "postman.json").read_text())["issues"]["7"]["crashes"] == 0


def test_start_builder_reads_labels_over_rest(stack):
    _, _, _, data, scripts, _, env = stack
    source = (AGENTS / "start-builder.ps1").read_text()
    launch = source.index("Start-Process")
    (scripts / "start-builder.real.ps1").write_text(
        source[:launch] + f'Set-Content "{data}/wsl-args.txt" $cmd\n'
    )
    (data / "issue.json").write_text(json.dumps({"labels": [{"name": "safety-critical"}]}))
    result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(scripts / "start-builder.real.ps1"), "-Issue", "99"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (data / "graphql.txt").exists()
    assert "claude-opus-5-5" in (data / "wsl-args.txt").read_text()
