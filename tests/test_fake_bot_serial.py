import pytest

from mlc.contract import SCHEMA_VERSION
from mlc.hil.serial_line import SerialTimeoutError
from mlc.sim.fake_bot import FakeBot, _expect_ok


def request(cmd):
    return {"schema_version": SCHEMA_VERSION, "id": f"t-{cmd}", "cmd": cmd}


@pytest.mark.parametrize("cmd", ["pause", "stop", "estop"])
def test_every_stop_path_sends_release_all_to_the_firmware(cmd):
    calls = []
    bot = FakeBot(release_inputs=lambda: calls.append("X"))
    reply = bot.handle(request(cmd))
    assert reply["ok"] is True
    assert calls == ["X"]
    assert bot.released_all == 1


def test_a_tripped_safety_rule_releases_all_on_the_firmware():
    calls = []
    bot = FakeBot(scenario="black_frame", release_inputs=lambda: calls.append("X"))
    assert bot.step()["bot"]["state"] == "paused"
    assert calls == ["X"]


@pytest.mark.parametrize("error", [OSError("port gone"), SerialTimeoutError("no reply")])
def test_a_failed_release_is_reported_not_confirmed(error):
    def fail():
        raise error

    bot = FakeBot(release_inputs=fail)
    reply = bot.handle(request("estop"))
    assert reply["ok"] is False
    assert "release all failed" in reply["error"]
    assert bot.state == "stopped"


def test_firmware_must_answer_ok_to_x():
    _expect_ok("OK")
    with pytest.raises(OSError, match="ERR"):
        _expect_ok("ERR")


def test_without_a_port_commands_still_release():
    bot = FakeBot()
    assert bot.handle(request("estop"))["ok"] is True
    assert bot.released_all == 1
