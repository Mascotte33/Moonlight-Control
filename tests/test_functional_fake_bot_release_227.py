import pytest

from mlc.contract import SCHEMA_VERSION
from mlc.sim.fake_bot import FakeBot


def request(cmd):
    return {"schema_version": SCHEMA_VERSION, "id": f"t-{cmd}", "cmd": cmd}


@pytest.mark.parametrize("cmd", ["pause", "stop", "estop"])
def test_stop_paths_release_again_after_a_safety_trip(cmd):
    calls = []
    bot = FakeBot(scenario="black_frame", release_inputs=lambda: calls.append("X"))
    assert bot.step()["bot"]["state"] == "paused"
    assert bot.handle(request(cmd))["ok"] is True
    assert calls == ["X", "X"]


def test_every_estop_on_a_stopped_bot_releases_again():
    calls = []
    bot = FakeBot(release_inputs=lambda: calls.append("X"))
    for _ in range(3):
        assert bot.handle(request("estop"))["ok"] is True
    assert calls == ["X", "X", "X"]
    assert bot.state == "stopped"


def test_failed_release_in_the_tick_still_pauses_and_counts():
    def fail():
        raise OSError("port gone")

    bot = FakeBot(scenario="black_frame", release_inputs=fail)
    assert bot.step()["bot"]["state"] == "paused"
    assert bot.released_all == 1


def test_resume_does_not_release_or_send_x():
    calls = []
    bot = FakeBot(release_inputs=lambda: calls.append("X"))
    bot.handle(request("pause"))
    assert bot.handle(request("resume"))["ok"] is True
    assert calls == ["X"]
