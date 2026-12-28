import contextlib
import os
import signal
import subprocess
import time

import pytest
from postman_helpers import PWSH

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


@contextlib.contextmanager
def waiter(scripts, state, env):
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    argv += ["-PollSeconds", "1", "-HeartbeatMinutes", "0"]
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        argv, env=env, stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    try:
        yield proc
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def wait_for_polls(proc, data, count):
    polls = data / "queue-polls.txt"
    deadline = time.time() + 40
    while time.time() < deadline:
        assert proc.poll() is None
        if polls.exists() and len(polls.read_text().split()) >= count:
            return
        time.sleep(0.2)
    pytest.fail(f"the queue was not read {count} times")


def test_heartbeat_fires_once_work_is_queued_after_a_quiet_beat(stack):
    _, _, _, data, scripts, state, env = stack
    (data / "agent-ready.json").write_text("[]")
    with waiter(scripts, state, env) as proc:
        wait_for_polls(proc, data, 2)
        (data / "queued.tmp").write_text(
            '[{"number": 1, "labels": [{"name": "agent-ready"}, {"name": "in-progress"}]},'
            ' {"number": 2, "labels": [{"name": "agent-ready"}]}]'
        )
        (data / "queued.tmp").replace(data / "agent-ready.json")
        out, _ = proc.communicate(timeout=40)
    assert "| HEARTBEAT |" in out


def test_message_is_delivered_while_the_queue_read_hangs(stack):
    _, _, _, data, scripts, state, env = stack
    (data / "queue-hang").write_text("")
    with waiter(scripts, state, env) as proc:
        wait_for_polls(proc, data, 1)
        (state / "inbox" / "1-a.msg").write_text("first")
        out, _ = proc.communicate(timeout=45)
    assert out.split() == ["first"]


def test_heartbeat_fires_when_the_queue_read_hangs(stack):
    _, _, _, data, scripts, state, env = stack
    (data / "queue-hang").write_text("")
    with waiter(scripts, state, env) as proc:
        out, _ = proc.communicate(timeout=45)
    assert "| HEARTBEAT |" in out
