import json
import time

import pytest
from test_functional_conformance_resume_retry import cli_run_with_stalled_estop_resume

from mlc.conformance import cli
from mlc.sim.fake_bot import FakeBot


def test_checker_without_final_pause_fails_the_assertion_and_shows_output(
    capsys, ipc_root, monkeypatch
):
    monkeypatch.setattr(cli, "leave_paused", lambda client: True)
    with pytest.raises(AssertionError) as err:
        with cli_run_with_stalled_estop_resume(capsys, ipc_root, lambda: time.sleep(1.5)):
            pass
    assert "resume == 'pause'" in str(err.value) or "'resume' == 'pause'" in str(err.value)
    assert "check(s) failed" in str(err.value)


def test_bot_that_ignores_pause_fails_the_state_assertion_and_shows_output(
    capsys, ipc_root, monkeypatch
):
    real_handle = FakeBot.handle

    def ignores_pause(self, req):
        if req.get("cmd") == "pause":
            return {"schema_version": 1, "id": req["id"], "ok": True}
        return real_handle(self, req)

    monkeypatch.setattr(FakeBot, "handle", ignores_pause)
    with pytest.raises(AssertionError) as err:
        with cli_run_with_stalled_estop_resume(capsys, ipc_root, lambda: time.sleep(1.5)):
            pass
    assert "== 'paused'" in str(err.value)
    assert "check(s) failed" in str(err.value)


def test_stalled_resume_is_the_first_command_of_the_estop_check(capsys, ipc_root, monkeypatch):
    seen: list[str] = []
    real_handle = FakeBot.handle

    def record(self, req):
        seen.append(req["cmd"])
        return real_handle(self, req)

    monkeypatch.setattr(FakeBot, "handle", record)
    at_stall: list[list[str]] = []

    def stall():
        at_stall.append(list(seen))
        time.sleep(1.5)

    with cli_run_with_stalled_estop_resume(capsys, ipc_root, stall) as (code, out):
        assert code != 0, out
    assert len(at_stall) == 1
    before = [c for c in at_stall[0] if c not in ("get_snapshot", "resume")]
    assert before[-1] == "stop", json.dumps(at_stall[0])
