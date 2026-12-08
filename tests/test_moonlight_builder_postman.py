import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from postman_helpers import PWSH, READY_BODY, board

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

OTHER = "Mascotte33/Moonlight"


def moonlight_board(*items):
    data = json.loads(board(*items))
    for item in data["items"]:
        item["content"]["repository"] = OTHER
    return json.dumps(data)


def pull(number, state="open", draft=False, merged_at=None):
    return {
        "number": number,
        "state": state,
        "draft": draft,
        "merged_at": merged_at,
        "html_url": f"https://example.test/pull/{number}",
    }


def other_repo_pulls(env, data, pulls):
    wrapper = data / "gh-api-other"
    gh = shutil.which("gh", path=env["PATH"])
    api = os.path.join(os.path.dirname(gh), "gh-api")
    shutil.move(api, wrapper)
    (data / "other-pulls.json").write_text(json.dumps(pulls))
    stub = Path(api)
    stub.write_text(
        "#!/bin/bash\n"
        f'case "$*" in *"repos/{OTHER}/pulls?head="*) [ -e "{data}/other-down" ] && exit 1; '
        f'cat "{data}/other-pulls.json";; *) exec "{wrapper}" "$@";; esac\n'
    )
    stub.chmod(0o755)


def test_dispatcher_starts_a_moonlight_issue_without_touching_this_repo_labels(stack):
    run, started, inbox, data, *_ = stack
    run(board_json=moonlight_board((224, "Ready", READY_BODY)))
    assert started() == [f"224 0 {OTHER}"]
    assert "--id item-224" in (data / "edits.txt").read_text()
    assert any(
        "dispatcher | issue Moonlight#224 | READY | builder started from the board |" in m
        for m in inbox()
    )
    assert not any("label failed" in m for m in inbox())


def test_dispatcher_does_not_confuse_the_same_number_in_the_two_repos(stack):
    run, started, *_ = stack
    run(running_txt="224\n", board_json=moonlight_board((224, "Ready", READY_BODY)))
    assert started() == [f"224 0 {OTHER}"]


def test_running_moonlight_builder_takes_a_slot_and_is_not_started_twice(stack):
    run, started, *_ = stack
    run(
        running_txt="ml224\n",
        board_json=json.dumps(
            {
                "items": json.loads(moonlight_board((224, "Ready", READY_BODY)))["items"]
                + json.loads(board((31, "Ready", READY_BODY), (32, "Ready", READY_BODY)))["items"]
            }
        ),
    )
    assert started() == ["31 0"]


def test_unready_moonlight_issue_goes_back(stack):
    run, started, inbox, *_ = stack
    run(board_json=moonlight_board((225, "Ready", "no sections")))
    assert started() == []
    assert any("issue Moonlight#225 | SKIPPED | not ready" in m for m in inbox())


def test_crashed_moonlight_builder_restarts_in_the_moonlight_repo(stack):
    run, started, inbox, data, _, state, _ = stack
    run([], exits_txt="ml224 1\n")
    assert started() == [f"224 0 {OTHER}"]
    assert "mlc-builder-ml224.exit.taken" in (data / "removed.txt").read_text()
    assert json.loads((state / "postman.json").read_text())["issues"]["ml224"]["crashes"] == 1
    run([], exits_txt="ml224 1\n")
    assert started()[-1] == f"224 1 {OTHER}"


def test_moonlight_ladder_message_names_the_moonlight_issue(stack):
    run, _, inbox, _, _, state, _ = stack
    (state / "postman.json").write_text(
        json.dumps({"issues": {"ml224": {"rung": 2, "crashes": 1, "handledHead": ""}}})
    )
    run([], exits_txt="ml224 1\n")
    assert any("| issue Moonlight#224 | FAILED | builder crashed twice" in m for m in inbox())


@pytest.mark.parametrize(
    ("pulls", "expected"),
    [
        ([pull(9)], "builder | issue Moonlight#224 | READY | builder finished, Moonlight PR #9"),
        ([pull(9, draft=True)], "STALLED | builder exited, Moonlight PR #9 is still a draft"),
        ([], "issue Moonlight#224 | STALLED | builder exited without a PR"),
    ],
)
def test_finished_moonlight_builder_is_judged_in_the_moonlight_repo(stack, pulls, expected):
    run, _, inbox, data, _, _, env = stack
    other_repo_pulls(env, data, pulls)
    run([], exits_txt="ml224 0\n")
    assert any(expected in m for m in inbox())
    assert not any("issue #224" in m or "issue #ml224" in m for m in inbox())


def test_merged_moonlight_pr_is_silent(stack):
    run, _, inbox, data, _, state, env = stack
    other_repo_pulls(env, data, [pull(9, "closed", merged_at="2026-12-01T00:00:00Z")])
    run([], exits_txt="ml224 0\n")
    assert not any("224" in m for m in inbox())
    assert "ml224" not in json.loads((state / "postman.json").read_text())["issues"]


def test_moonlight_exit_waits_while_github_is_unreachable(stack):
    run, _, inbox, data, _, state, env = stack
    other_repo_pulls(env, data, [pull(9)])
    (data / "other-down").write_text("")
    run([], exits_txt="ml224 0\n")
    assert not any("224" in m for m in inbox())
    assert json.loads((state / "postman.json").read_text())["finished"] == ["ml224"]
    (data / "other-down").unlink()
    run([])
    assert sum("issue Moonlight#224 | READY" in m for m in inbox()) == 1


def test_exit_script_keeps_the_moonlight_prefix(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    (home / "mlc-builder-224.exit").write_text("0\n")
    (home / "mlc-builder-ml224.exit").write_text("1\n")
    (home / "mlc-builder-ml224.log").write_text(
        'START 1\n{"type":"result","api_error_status":429}\n'
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, temporary HOME
        [shutil.which("bash"), str(scripts / "read-exits.sh")],
        env=dict(os.environ, HOME=str(home)),
        capture_output=True,
        text=True,
        check=True,
    )
    assert sorted(result.stdout.splitlines()) == ["224 0", "ml224 1 limit:"]


def test_moonlight_issue_is_held_while_that_repo_has_no_safety_critical_label(stack):
    run, started, inbox, data, *_ = stack
    (data / "other-labels.txt").write_text("bug\nnot-safety-critical\n")
    items = json.loads(moonlight_board((224, "Ready", READY_BODY)))["items"]
    items += json.loads(board((31, "Ready", READY_BODY), (32, "Ready", READY_BODY)))["items"]
    run(board_json=json.dumps({"items": items}))
    assert started() == ["31 0", "32 0"]
    edits = (data / "edits.txt").read_text().splitlines()
    assert any("--id item-224" in e and "950dcb0a" in e for e in edits)
    assert not any("--id item-224" in e and "e686d272" in e for e in edits)
    assert any(
        "dispatcher | issue Moonlight#224 | SKIPPED | "
        "Mascotte33/Moonlight has no safety-critical label"
        in m
        for m in inbox()
    )


def test_moonlight_issue_waits_when_its_labels_cannot_be_read(stack):
    run, started, inbox, data, *_ = stack
    (data / "labels-down").write_text("")
    run(board_json=moonlight_board((224, "Ready", READY_BODY)))
    assert started() == []
    assert not (data / "edits.txt").exists()
    assert not any("224" in m for m in inbox())
    (data / "labels-down").unlink()
    run(board_json=moonlight_board((224, "Ready", READY_BODY)))
    assert started() == [f"224 0 {OTHER}"]


def test_this_repo_dispatch_never_reads_moonlight_labels(stack):
    run, started, _, data, *_ = stack
    (data / "labels-down").write_text("")
    run(board_json=board((31, "Ready", READY_BODY)))
    assert started() == ["31 0"]
