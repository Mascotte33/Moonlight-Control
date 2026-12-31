import time
from pathlib import Path

import pytest
from postman_helpers import PWSH, pr, usage
from test_functional_builder_fallback_login import (
    HAS_TOKEN,
    event,
    having,
    limited_exit,
    lines,
    saved,
    store,
)
from test_functional_fallback_followup_522 import conflict, kill_at_removal

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def test_each_refused_launch_of_a_batch_keeps_its_own_round(stack):
    run, started, _, _, _, state, _ = stack
    prs = [
        pr(number=16, head="bbb", branch="claude/issue-14", checks="FAILURE"),
        *conflict(number=17, branch="claude/issue-15"),
    ]
    issues = {"14": {"rung": 1, "crashes": 0, "handledHead": ""}}
    (state / "postman.json").write_text('{"issues": {}}')
    store(state, issues=issues)
    run(prs, usage_txt=usage(status="rejected"), token_txt=HAS_TOKEN, probe_txt=event(five=0.9))
    assert started() == []
    assert saved(state)["limited"] == ["14", "15"]
    past = int(time.time()) - 5
    store(
        state,
        limited=["13", "14", "15"],
        pausedUntil=past,
        logins={**saved(state)["logins"], "main": past},
    )
    run(prs, usage_txt="")
    assert sorted(started()) == ["13 0", "14 2", "15 3"]
    run(prs)
    assert len(started()) == 3


def test_refused_rebase_round_survives_paused_runs_before_the_reset(stack):
    run, started, inbox, data, _, state, _ = stack
    run(
        conflict(),
        usage_txt=usage(status="rejected"),
        token_txt=HAS_TOKEN,
        probe_txt=event(five=0.9),
    )
    for _ in range(2):
        run(conflict())
    assert started() == []
    assert len(having(inbox, "PAUSED")) == 1
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "fallback": past})
    run(conflict(), probe_txt=event())
    assert started() == ["13 3"]
    assert lines(data, "logins.txt") == ["13 fallback"]


@pytest.mark.parametrize(
    ("probe", "text"),
    [
        ("", "main login limited, fallback could not be checked"),
        (event(five=0.9), "both logins are limited"),
    ],
)
def test_killed_run_with_a_token_keeps_the_pause_and_its_true_reason(stack, probe, text):
    run, started, inbox, data, _, state, _ = stack
    kill_at_removal(stack, exits_txt="13 1 limit:\n", token_txt=HAS_TOKEN, probe_txt=probe)
    db = saved(state)
    assert db["pausedUntil"] == min(db["logins"]["main"], db["logins"]["fallback"])
    assert db["pausedUntil"] > time.time()
    assert db["limited"] == ["13"]
    assert having(inbox, "PAUSED") == []
    for _ in range(2):
        run([], exits_txt="")
    assert started() == []
    assert len(lines(data, "probes.txt")) == 1
    assert len(having(inbox, "PAUSED")) == 1
    assert text in having(inbox, "PAUSED")[0]


@pytest.mark.parametrize("fault", ["exec sleep 60", "exit 1"])
def test_probe_that_hangs_or_fails_in_wsl_is_reported_as_not_checked(stack, fault):
    run, started, inbox, _, _, state, env = stack
    wsl = Path(env["PATH"].split(":")[0]) / "wsl.exe"
    broken = f'#!/bin/bash\ncase "$*" in *"claude -p ok"*) {fault};; esac\n'
    wsl.write_text(wsl.read_text().replace("#!/bin/bash\n", broken, 1))
    run([], extra=("-WslTimeoutSec", "6"), exits_txt=limited_exit(), token_txt=HAS_TOKEN)
    assert started() == []
    assert saved(state)["logins"]["unread"] is True
    assert 0 < saved(state)["pausedUntil"] - time.time() <= 900
    assert len(having(inbox, "PAUSED")) == 1
    assert "fallback could not be checked" in having(inbox, "PAUSED")[0]


def test_limit_seen_on_a_running_fallback_builder_clears_the_unread_state(stack):
    run, _, inbox, _, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt="")
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "fallback": past})
    run([], exits_txt=limited_exit(3600, " fallback"))
    assert saved(state)["logins"]["unread"] is False
    assert "both logins are limited" in having(inbox, "PAUSED")[-1]
