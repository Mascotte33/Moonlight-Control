import json
import time
from pathlib import Path

import pytest
from postman_helpers import PWSH, pr, usage
from test_functional_builder_fallback_login import (
    HAS_TOKEN,
    event,
    having,
    launch,
    limited_exit,
    lines,
    saved,
    store,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

KILL = 'case "$*" in *"rm -f"*) kill -9 $PPID; exit 1;; esac\n'


def conflict(**changes):
    return [{**pr(**changes), "mergeable": "CONFLICTING"}]


def refuse(stack, prs, rung=None):
    run, started, _, _, _, state, _ = stack
    if rung is not None:
        issues = {"13": {"rung": rung, "crashes": 0, "handledHead": ""}}
        (state / "postman.json").write_text(json.dumps({"issues": issues}))
    run(prs, usage_txt=usage(status="rejected"), token_txt=HAS_TOKEN, probe_txt=event(five=0.9))
    assert started() == []
    assert saved(state)["limited"] == ["13"]


def resume(stack, prs, **files):
    run, _, _, _, _, state, _ = stack
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "main": past})
    run(prs, usage_txt="", **files)


@pytest.mark.parametrize("rung", [None, 1, 2, 4])
def test_refused_rebase_round_comes_back_as_a_rebase_round(stack, rung):
    _, started, _, data, _, state, _ = stack
    refuse(stack, conflict(), rung)
    resume(stack, conflict())
    assert started() == ["13 3"]
    assert lines(data, "logins.txt") == ["13 main"]
    assert not saved(state)["limited"]


def test_held_round_is_used_once(stack):
    run, started, *_ = stack
    refuse(stack, conflict())
    resume(stack, conflict())
    run(conflict(), exits_txt=limited_exit(-5))
    assert started() == ["13 3", "13 0"]


def test_held_round_survives_a_failed_exit_removal(stack):
    run, started, _, data, _, state, _ = stack
    refuse(stack, conflict())
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "main": past})
    (data / "rm-fail").touch()
    run(conflict(), code=1, usage_txt="", exits_txt="40 0\n")
    assert started() == []
    (data / "rm-fail").unlink()
    run(conflict())
    assert started() == ["13 3"]


def kill_at_removal(stack, **files):
    run, *_, env = stack
    wsl = Path(env["PATH"].split(":")[0]) / "wsl.exe"
    text = wsl.read_text()
    wsl.write_text(text.replace("#!/bin/bash\n", "#!/bin/bash\n" + KILL, 1))
    run([], code=-9, **files)
    wsl.write_text(text)


def test_pause_without_a_reset_time_survives_a_killed_run(stack):
    run, started, inbox, _, _, state, _ = stack
    kill_at_removal(stack, exits_txt="13 1 limit:\n")
    assert 3500 < saved(state)["pausedUntil"] - time.time() <= 3600
    assert having(inbox, "PAUSED") == []
    for _ in range(2):
        run([], exits_txt="")
    assert started() == []
    assert saved(state)["limited"] == ["13"]
    assert len(having(inbox, "PAUSED")) == 1
    assert "builder hit the usage limit" in having(inbox, "PAUSED")[0]


def test_pause_note_of_a_killed_run_is_dropped_once_the_pause_is_over(stack):
    run, started, inbox, _, _, state, _ = stack
    kill_at_removal(stack, exits_txt="13 1 limit:\n")
    store(state, pausedUntil=int(time.time()) - 5)
    run([], exits_txt="")
    assert started() == ["13 0"]
    assert having(inbox, "PAUSED") == []


def test_failed_removal_keeps_no_pause_and_no_note(stack):
    run, _, inbox, data, _, state, _ = stack
    (data / "rm-fail").touch()
    run([], code=1, exits_txt="13 1 limit:\n")
    assert not saved(state)["pausedUntil"]
    assert not saved(state)["pauseNote"]
    assert having(inbox, "PAUSED") == []


def test_real_limit_after_an_unreadable_probe_says_both_are_limited(stack):
    run, _, inbox, _, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt="")
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "fallback": past})
    run([], probe_txt=event(five=0.9))
    first, second = having(inbox, "PAUSED")
    assert "main login limited, fallback could not be checked" in first
    assert "both logins are limited" in second


def test_logins_saved_before_this_version_still_take_an_unreadable_probe(stack):
    run, started, inbox, _, _, state, _ = stack
    old = {"main": 0, "fallback": 0, "refused": 0, "told": False, "unknown": 0, "quiet": False}
    (state / "postman.json").write_text(json.dumps({"logins": old}))
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt="")
    assert started() == []
    assert "fallback could not be checked" in having(inbox, "PAUSED")[0]


@pytest.mark.parametrize("login", ["main", "fallback"])
def test_launch_does_not_set_the_scrub_flag_that_stops_claude_without_bubblewrap(tmp_path, login):
    cmd, _ = launch(tmp_path, login)
    assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" not in cmd
