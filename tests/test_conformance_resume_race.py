import json
import time

import pytest
from conformance_bot import StubBot

from mlc.conformance import checks
from mlc.conformance.cli import main
from mlc.conformance.client import BotClient, CheckFailed
from mlc.sim.fake_bot import FakeBot

LAST_TICK_BEFORE_STUCK = 20
RESUME_LINE = "resume -> running (or refused while a rule is tripped)"


def delayed_resume_stub(ipc_root) -> tuple[StubBot, list[dict]]:
    bot = FakeBot(scenario="stuck")
    replies: list[dict] = []

    def hold_until_resume(snap):
        if not replies:
            bot.seq = 0
        return json.dumps(snap).encode()

    def land_resume_late(raw, bot):
        req = json.loads(raw)
        if req["cmd"] != "resume":
            return json.dumps(bot.handle(req)).encode()
        if not replies:
            bot.seq = LAST_TICK_BEFORE_STUCK
        replies.append(bot.handle(req))
        return json.dumps(replies[-1]).encode()

    return StubBot(ipc_root, bot, publish=hold_until_resume, reply=land_resume_late), replies


def test_rule_tripping_on_the_tick_after_resume_is_conformant(capsys, ipc_root):
    stub, replies = delayed_resume_stub(ipc_root)
    with stub:
        code = main([*stub.args, "--timeout", "2"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert f"PASS  {RESUME_LINE}" in out
    assert [r["ok"] for r in replies[:2]] == [True, False]


def test_refusal_is_not_judged_on_a_queued_older_snapshot(ipc_root):
    with StubBot(ipc_root, FakeBot(scenario="stuck")) as stub:
        client = BotClient(stub.args[1], stub.args[3], ipc_root / "s.json", 2.0)
        try:
            stub.bot.seq = 0
            checks.pause(client)
            time.sleep(0.3)
            stub.bot.seq = LAST_TICK_BEFORE_STUCK + 1
            checks.resume(client)
        finally:
            client.close()


def acks_resume_but_stays_paused(scenario: str):
    def reply(raw, bot):
        req = json.loads(raw)
        if req["cmd"] != "resume":
            return json.dumps(bot.handle(req)).encode()
        return json.dumps({"schema_version": 1, "id": req["id"], "ok": True}).encode()

    return FakeBot(scenario=scenario), reply


@pytest.mark.parametrize("scenario", ["black_frame", "hunt"])
def test_bot_that_acks_resume_without_running_still_fails(scenario, ipc_root):
    bot, reply = acks_resume_but_stays_paused(scenario)
    with StubBot(ipc_root, bot, reply=reply) as stub:
        client = BotClient(stub.args[1], stub.args[3], ipc_root / "s.json", 0.4)
        try:
            checks.pause(client)
            with pytest.raises(CheckFailed, match="no snapshot showed state=running"):
                checks.resume(client)
        finally:
            client.close()
