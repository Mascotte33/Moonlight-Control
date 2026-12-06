import json
import time

import pytest
from postman_helpers import (
    PWSH,
    pr,
    wsl_messages,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def wsl_outage(stack, mode, extra=()):
    run, started, inbox, data, _, state, _ = stack
    (data / "running.txt").write_text("13\n")
    run([pr(test="FAIL")])
    before = json.loads((state / "postman.json").read_text())
    (data / mode).write_text("")
    started_before = started()
    t0 = time.time()
    run([pr(test="FAIL", head="bbb")], code=1, extra=extra)
    after = json.loads((state / "postman.json").read_text())
    assert started() == started_before
    assert after["issues"] == before["issues"]
    assert after["finished"] == before["finished"]
    return time.time() - t0


def test_wsl_error_text_is_not_read_as_issue_numbers(stack):
    _, _, inbox, *_ = stack
    wsl_outage(stack, "wsl-fail")
    assert len(wsl_messages(inbox)) == 1


def test_hung_wsl_is_killed_after_the_timeout(stack):
    _, _, inbox, *_ = stack
    assert wsl_outage(stack, "wsl-hang", extra=("-WslTimeoutSec", "2")) < 30
    assert len(wsl_messages(inbox)) == 1


def test_second_run_during_the_same_outage_sends_no_second_message(stack):
    run, _, inbox, data, *_ = stack
    wsl_outage(stack, "wsl-fail")
    run([pr(test="FAIL", head="ccc")], code=1)
    assert len(wsl_messages(inbox)) == 1
    (data / "wsl-fail").unlink()
    run([pr(test="FAIL", head="ddd")])
    (data / "wsl-fail").write_text("")
    run([], code=1)
    assert len(wsl_messages(inbox)) == 2


def test_only_plain_numbers_from_wsl_are_used(stack):
    run, started, _, _, _, state, _ = stack
    run([], running_txt="The\nError\n13\n", exits_txt="Th\n13 x\n 7 1\n")
    assert "Th" not in (state / "postman.json").read_text()
    assert started() == ["7 0"]
