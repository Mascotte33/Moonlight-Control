import json
import threading
import time
from contextlib import contextmanager

import pytest
from conformance_bot import StubBot

from mlc.conformance import checks
from mlc.conformance.cli import main
from mlc.conformance.client import BotClient, CheckFailed, LiveModeOn
from mlc.sim.fake_bot import FakeBot


def lying_bot(second: dict | None, live_after_resume: bool = False):
    acks: list[dict] = []

    def publish(snap):
        if acks:
            snap["bot"]["state"] = "paused"
            snap["safety"]["tripped"] = ["stuck"]
            if live_after_resume:
                snap["bot"]["live_mode"] = True
        return json.dumps(snap).encode()

    def reply(raw, bot):
        req = json.loads(raw)
        if req["cmd"] != "resume":
            return json.dumps(bot.handle(req)).encode()
        if not acks:
            out = {"schema_version": 1, "id": req["id"], "ok": True}
        else:
            out = {"schema_version": 1, "id": req["id"], **second}
        acks.append(out)
        return json.dumps(out).encode()

    return FakeBot(scenario="hunt"), publish, reply


def run_resume(ipc_root, second, live_after_resume=False, timeout_s=0.6):
    bot, publish, reply = lying_bot(second, live_after_resume)
    with StubBot(ipc_root, bot, publish=publish, reply=reply) as stub:
        client = BotClient(stub.args[1], stub.args[3], ipc_root / "s.json", timeout_s)
        try:
            checks.pause(client)
            with pytest.raises(CheckFailed) as err:
                checks.resume(client)
        finally:
            client.close()
        return err.value, stub.commands()


def test_second_resume_acked_while_still_paused_fails(ipc_root):
    err, cmds = run_resume(ipc_root, {"ok": True})
    assert "no snapshot showed state=running" in str(err)
    assert cmds.count("resume") == 2


def test_second_resume_refused_without_error_fails(ipc_root):
    err, cmds = run_resume(ipc_root, {"ok": False})
    assert "resume refused without an error message" in str(err)
    assert cmds.count("resume") == 2


def test_second_refusal_with_untripped_fresh_snapshot_fails(ipc_root):
    err, cmds = run_resume(ipc_root, {"ok": False, "error": "safety rule active"})
    assert "but no safety rule is tripped" in str(err)
    assert cmds.count("resume") == 2
    assert cmds[-1] == "get_snapshot"


def test_live_mode_after_first_resume_sends_no_second_resume(ipc_root):
    err, cmds = run_resume(ipc_root, {"ok": True}, live_after_resume=True)
    assert isinstance(err, LiveModeOn)
    assert cmds.count("resume") == 1
    assert cmds[-1] == "resume"


@contextmanager
def cli_run_with_stalled_estop_resume(capsys, ipc_root, stall):
    bot, publish, reply = lying_bot({"ok": True})
    resumes = []

    def stalling_reply(raw, bot):
        if json.loads(raw)["cmd"] == "resume":
            resumes.append(raw)
            if len(resumes) == 3:
                stall()
        return reply(raw, bot)

    with StubBot(ipc_root, bot, publish=publish, reply=stalling_reply) as stub:
        code = main([*stub.args, "--timeout", "0.6"])
        out = capsys.readouterr().out
        yield code, out
        stub.wait_until(lambda: stub.commands()[-1] == "pause" and bot.state == "paused")
        cmds = stub.commands()
    assert cmds[-1] == "pause", out
    assert bot.state == "paused", out


@pytest.mark.parametrize("stall_s", [0.0, 1.5])
def test_cli_reports_fail_and_leaves_bot_paused_when_second_resume_is_acked(
    capsys, ipc_root, stall_s
):
    with cli_run_with_stalled_estop_resume(capsys, ipc_root, lambda: time.sleep(stall_s)) as (
        code,
        out,
    ):
        assert code != 0, out
        assert "FAIL  resume -> running (or refused while a rule is tripped)" in out


def test_cli_reports_failed_final_pause_when_stub_stalls_past_the_timeout(capsys, ipc_root):
    checker_done = threading.Event()
    with cli_run_with_stalled_estop_resume(capsys, ipc_root, lambda: checker_done.wait(10)) as (
        code,
        out,
    ):
        checker_done.set()
        assert code != 0, out
        assert "FAIL  final pause: no reply to 'pause' within 0.6 s" in out
