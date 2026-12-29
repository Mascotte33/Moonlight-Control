import json
import time

import pytest
from conformance_bot import StubBot

from mlc.conformance import checks
from mlc.conformance.client import BotClient, CheckFailed
from mlc.sim.fake_bot import FakeBot


def with_reply_ts(shift):
    def reply(raw, bot):
        out = bot.handle(json.loads(raw))
        out["snapshot"]["ts"] = shift(out["snapshot"]["ts"])
        return json.dumps(out).encode()

    return reply


def client_for(stub: StubBot) -> BotClient:
    state, command, file = stub.args[1::2][:3]
    return BotClient(state, command, file, 1.0)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 10**400])
def test_get_snapshot_ts_that_is_not_a_time_fails(ipc_root, value):
    with StubBot(ipc_root, FakeBot(), reply=with_reply_ts(lambda ts: value)) as stub:
        client = client_for(stub)
        try:
            with pytest.raises(CheckFailed, match="get_snapshot snapshot ts is .*not a time"):
                checks.get_snapshot(client)
        finally:
            client.close()


def test_get_snapshot_ts_ahead_counts_towards_the_clock_offset(ipc_root):
    with StubBot(ipc_root, FakeBot(), reply=with_reply_ts(lambda ts: time.time() + 5)) as stub:
        client = client_for(stub)
        try:
            checks.get_snapshot(client)
            assert 4 < client.clock_ahead_s <= 5
        finally:
            client.close()


@pytest.mark.parametrize("value", [10**400, -(10**400)])
def test_published_ts_too_large_for_a_float_is_a_check_failure(ipc_root, value):
    with StubBot(ipc_root, FakeBot()) as stub:
        client = client_for(stub)
        try:
            snap = client.snapshot()
            with pytest.raises(CheckFailed, match="not a time"):
                client._parse_state(json.dumps({**snap, "ts": value}), "state endpoint")
        finally:
            client.close()
