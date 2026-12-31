import json
import os
import subprocess
import time
from pathlib import Path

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


def wait_inbox_argv(scripts, state):
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    return argv + ["-PollSeconds", "1", "-HeartbeatMinutes", "0"]


@pytest.mark.parametrize("queue", ["[]", '[{"number": 1, "labels": [{"name": "in-progress"}]}]'])
def test_wait_inbox_keeps_waiting_when_nothing_is_queued(stack, queue):
    _, _, _, data, scripts, state, env = stack
    (data / "agent-ready.json").write_text(queue)
    with subprocess.Popen(  # noqa: S603 - fixed argv
        wait_inbox_argv(scripts, state), env=env, stdout=subprocess.PIPE, text=True
    ) as waiter:
        polls = data / "queue-polls.txt"
        deadline = time.time() + 40
        while time.time() < deadline and waiter.poll() is None:
            if polls.exists() and len(polls.read_text().split()) >= 2:
                break
            time.sleep(0.2)
        assert waiter.poll() is None
        (state / "inbox" / "1-a.msg").write_text("first")
        out, _ = waiter.communicate(timeout=40)
    assert out.split() == ["first"]


@pytest.mark.parametrize(
    "queue",
    [
        '[{"number": 1, "labels": [{"name": "agent-ready"}]}]',
        '[{"number": 1, "labels": [{"name": "in-progress"}]}, {"number": 2, "labels": []}]',
        "not json",
        "",
        None,
    ],
)
def test_wait_inbox_heartbeat_when_work_is_queued_or_github_is_unreadable(stack, queue):
    _, _, _, data, scripts, state, env = stack
    if queue is not None:
        (data / "agent-ready.json").write_text(queue)
    result = subprocess.run(  # noqa: S603 - fixed argv
        wait_inbox_argv(scripts, state), env=env, capture_output=True, text=True, timeout=60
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


@pytest.mark.parametrize("delay", [0, 11], ids=["quick", "slow-runner"])
def test_wait_inbox_drops_a_heartbeat_when_a_pause_starts_during_the_read(stack, delay):
    _, _, _, data, scripts, state, env = stack
    (data / "agent-ready.json").write_text('[{"number": 1, "labels": []}]')
    paused = json.dumps({"pausedUntil": int(time.time()) + 3600})
    (data / "pause.json").write_text(paused)
    gh = Path(env["PATH"].split(os.pathsep)[0]) / "gh-api"
    body = gh.read_text()
    marker = f'echo x >> "{data}/queue-polls.txt"; '
    assert marker in body
    copy = f'cp "{data}/pause.json" "{state}/postman.json"; '
    gh.write_text(body.replace(marker, f"sleep {delay}; {copy}{marker}"))
    polls = data / "queue-polls.txt"
    with subprocess.Popen(  # noqa: S603 - fixed argv
        wait_inbox_argv(scripts, state), env=env, stdout=subprocess.PIPE, text=True
    ) as waiter:
        deadline = time.time() + 60
        while time.time() < deadline and waiter.poll() is None and not polls.exists():
            time.sleep(0.2)
        assert polls.exists()
        with pytest.raises(subprocess.TimeoutExpired):
            waiter.wait(timeout=8)
        waiter.kill()
        out, _ = waiter.communicate(timeout=40)
    assert polls.read_text().split() == ["x"]
    assert "HEARTBEAT" not in out
