import json
import subprocess
import time

import pytest
from postman_helpers import (
    PWSH,
    pr,
    usage,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def test_wait_inbox_heartbeat_when_nothing_arrives(stack):
    _, _, _, _, scripts, state, env = stack
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            PWSH,
            "-NoProfile",
            "-File",
            str(scripts / "wait-inbox.ps1"),
            "-StateDir",
            str(state),
            "-PollSeconds",
            "1",
            "-HeartbeatMinutes",
            "0",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "| HEARTBEAT |" in result.stdout


def test_usage_limit_pauses_everything_and_tells_the_lead_once(stack):
    run, started, inbox, *_ = stack
    run([pr(checks="FAILURE")], usage_txt=usage(status="rejected"))
    run([pr(checks="FAILURE")])
    assert started() == []
    msgs = inbox()
    assert len(msgs) == 1
    assert "| PAUSED | five_hour limit reached" in msgs[0]


def test_expired_limit_does_not_pause(stack):
    run, started, *_ = stack
    run([pr(checks="FAILURE")], usage_txt=usage(status="rejected", resets_in=-60))
    assert started() == ["13 1"]


def test_auditor_runs_on_last_day_only_with_budget_left(stack):
    run, started, inbox, *_ = stack
    run([], usage_txt=usage(week_util=0.5, week_resets_in=5 * 86400))
    assert started() == []
    run([], usage_txt=usage(week_util=0.5, week_resets_in=10 * 3600))
    run([])
    assert started() == ["auditor"]


def test_auditor_skipped_when_week_is_nearly_used(stack):
    run, started, inbox, *_ = stack
    run([], usage_txt=usage(week_util=0.85, week_resets_in=10 * 3600))
    assert started() == []
    assert "| auditor | SKIPPED | weekly usage 85" in inbox()[0]


def test_wait_inbox_prints_messages_in_order_and_files_them(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "2-b.msg").write_text("second")
    (inbox / "1-a.msg").write_text("first")
    result = subprocess.run(  # noqa: S603 - fixed argv
        [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout.split() == ["first", "second"]
    assert list(inbox.glob("*.msg")) == []
    assert len(list((inbox / "done").glob("*.msg"))) == 2


def test_wait_inbox_holds_messages_while_paused(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    paused = {"pausedUntil": int(time.time()) + 3600}
    (state / "postman.json").write_text(json.dumps(paused))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run(argv + ["-PollSeconds", "1"], env=env, capture_output=True, timeout=8)  # noqa: S603
    assert [p.name for p in inbox.glob("*.msg")] == ["1-a.msg"]


def test_wait_inbox_sends_no_heartbeat_while_paused(stack):
    _, _, _, _, scripts, state, env = stack
    paused = {"pausedUntil": int(time.time()) + 3600}
    (state / "postman.json").write_text(json.dumps(paused))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    argv += ["-PollSeconds", "1", "-HeartbeatMinutes", "0"]
    with pytest.raises(subprocess.TimeoutExpired) as e:
        subprocess.run(argv, env=env, capture_output=True, timeout=8)  # noqa: S603
    assert b"HEARTBEAT" not in (e.value.stdout or b"")


def test_wait_inbox_delivers_waiting_messages_before_any_heartbeat(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    result = subprocess.run(  # noqa: S603 - fixed argv
        argv + ["-HeartbeatMinutes", "0"], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.stdout.split() == ["first"]


def test_wait_inbox_delivers_when_postman_state_is_corrupt(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    (state / "postman.json").write_text('{"issues":{')
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["first"]


def test_wait_inbox_releases_messages_when_the_pause_ends(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("held")
    (state / "postman.json").write_text(json.dumps({"pausedUntil": int(time.time()) + 3}))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    started = time.time()
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["held"]
    assert time.time() - started >= 2
    assert list(inbox.glob("*.msg")) == []


def test_wait_inbox_ignores_a_pause_that_already_ended(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("now")
    (state / "postman.json").write_text(json.dumps({"pausedUntil": 1, "issues": {}}))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["now"]
