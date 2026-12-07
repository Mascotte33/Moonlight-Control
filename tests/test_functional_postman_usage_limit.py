import json
import os
import subprocess
import time

import pytest
from postman_helpers import AGENTS, PWSH

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

LIMIT_RESULT = (
    '{"type":"result","is_error":true,"api_error_status":429,"result":"usage_limit_reached"}'
)


def test_limit_exit_pauses_without_counting_a_crash_and_tells_once(stack):
    run, started, inbox, _, _, state, _ = stack
    reset = int(time.time()) + 7200
    run([], exits_txt=f"13 1 limit:{reset}\n")
    run([])
    run([])
    assert started() == []
    assert len(inbox()) == 1
    assert "| usage | PAUSED | builder hit the usage limit" in inbox()[0]
    db = json.loads((state / "postman.json").read_text())
    assert db["pausedUntil"] == reset
    assert "13" not in db["issues"] or db["issues"]["13"]["crashes"] == 0


def test_restart_after_the_reset_time_passed(stack):
    run, started, inbox, _, _, state, _ = stack
    run([], exits_txt=f"13 1 limit:{int(time.time()) + 7200}\n")
    db = json.loads((state / "postman.json").read_text())
    db["pausedUntil"] = int(time.time()) - 5
    (state / "postman.json").write_text(json.dumps(db))
    run([])
    run([])
    assert started() == ["13 0"]
    assert len(inbox()) == 1


def test_limit_without_reset_time_pauses_an_hour(stack):
    run, started, _, _, _, state, _ = stack
    run([], exits_txt="13 1 limit:\n")
    until = json.loads((state / "postman.json").read_text())["pausedUntil"]
    assert 3500 < until - time.time() <= 3600
    assert started() == []


def test_normal_crash_still_restarts(stack):
    run, started, inbox, *_ = stack
    run([], exits_txt="13 1\n")
    assert started() == ["13 0"]
    assert inbox() == []


def read_exits(tmp_path, code, result_line):
    (tmp_path / "mlc-builder-13.exit").write_text(f"{code}\n")
    log = f'{{"type":"rate_limit_event","rate_limit_info":{{"resetsAt":1234567}}}}\n{result_line}\n'
    (tmp_path / "mlc-builder-13.log").write_text(log)
    out = subprocess.run(  # noqa: S603 - fixed argv
        ["/bin/bash", "-c", (AGENTS / "read-exits.sh").read_text()],
        env=dict(os.environ, HOME=str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.stdout.strip()


def test_read_exits_flags_a_limit_result_with_its_reset(tmp_path):
    assert read_exits(tmp_path, 1, LIMIT_RESULT) == "13 1 limit:1234567"


def test_read_exits_leaves_other_failures_alone(tmp_path):
    assert read_exits(tmp_path, 1, '{"type":"result","is_error":true,"result":"boom"}') == "13 1"


def test_read_exits_ignores_a_limit_result_when_the_builder_exited_cleanly(tmp_path):
    assert read_exits(tmp_path, 0, LIMIT_RESULT) == "13 0"


def test_read_exits_flags_a_bare_429_status(tmp_path):
    line = '{"type":"result","is_error":true,"api_error_status":429}'
    assert read_exits(tmp_path, 1, line) == "13 1 limit:1234567"
