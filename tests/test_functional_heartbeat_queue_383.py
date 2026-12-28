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


def fake_gh(tmp_path, env, body):
    bin_dir = tmp_path / "own-gh"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/bin/sh\n{body}\n")
    (bin_dir / "gh").chmod(0o755)
    return {**env, "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}"}


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="needs /proc")
@pytest.mark.parametrize("wake", ["message", "deadline"])
def test_hung_queue_read_is_killed_when_the_waiter_returns(stack, tmp_path, wake):
    *_, scripts, state, env = stack
    pid_file = tmp_path / "gh.pid"
    env = fake_gh(tmp_path, env, f'echo $$ > "{pid_file}"\nexec sleep 90')
    with waiter(scripts, state, env) as proc:
        deadline = time.time() + 40
        while not (pid_file.exists() and pid_file.read_text().strip()):
            assert time.time() < deadline
            time.sleep(0.2)
        pid = int(pid_file.read_text())
        if wake == "message":
            (state / "inbox" / "1-a.msg").write_text("first")
        proc.communicate(timeout=45)
        assert not alive(pid)


def test_pause_started_during_the_queue_read_holds_the_beat(stack, tmp_path):
    *_, scripts, state, env = stack
    started, release = tmp_path / "started", tmp_path / "release"
    env = fake_gh(
        tmp_path,
        env,
        f'echo x >> "{started}"\nwhile [ ! -e "{release}" ]; do sleep 0.2; done\n'
        """echo '[{"number": 2, "labels": [{"name": "agent-ready"}]}]'""",
    )
    with waiter(scripts, state, env) as proc:
        deadline = time.time() + 40
        while not started.exists():
            assert time.time() < deadline
            time.sleep(0.2)
        (state / "postman.json").write_text(f'{{"pausedUntil": {int(time.time()) + 3600}}}')
        release.write_text("")
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=8)
        (state / "postman.json").write_text('{"pausedUntil": 0}')
        out, _ = proc.communicate(timeout=40)
    assert "| HEARTBEAT |" in out


def test_queue_reply_larger_than_a_pipe_buffer_is_read_in_full(stack):
    _, _, _, data, scripts, state, env = stack
    busy = '{"number": 1, "body": "%s", "labels": [{"name": "in-progress"}]}' % ("x" * 3000)
    (data / "agent-ready.json").write_text(f"[{','.join([busy] * 100)}]")
    with waiter(scripts, state, env) as proc:
        wait_for_polls(proc, data, 3)
        (state / "inbox" / "1-a.msg").write_text("first")
        out, _ = proc.communicate(timeout=40)
    assert out.split() == ["first"]


def test_heartbeat_fires_when_gh_cannot_be_started(stack, tmp_path):
    *_, scripts, state, env = stack
    empty = tmp_path / "no-gh"
    empty.mkdir()
    with waiter(scripts, state, {**env, "PATH": str(empty)}) as proc:
        out, _ = proc.communicate(timeout=40)
    assert "| HEARTBEAT |" in out
