import time

import pytest

from mlc.sim.fake_bot import SCENARIOS, FakeBot


def cmd(name, i="1"):
    return {"schema_version": 1, "id": i, "cmd": name}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_scenario_emits_valid_snapshots(scenario):
    bot = FakeBot(scenario=scenario, seed=1)
    for _ in range(60):
        bot.step()


def test_deterministic_for_seed():
    a, b = FakeBot(seed=7), FakeBot(seed=7)
    for _ in range(10):
        sa, sb = a.step(now=1.0), b.step(now=1.0)
    assert sa["position"] == sb["position"] and sa["vitals"]["hp_pct"] == sb["vitals"]["hp_pct"]


def test_live_mode_off_by_default():
    assert FakeBot().step()["bot"]["live_mode"] is False


@pytest.mark.parametrize(
    "scenario,rule", [("black_frame", "black_frame"), ("arduino_lost", "arduino_disconnected")]
)
def test_safety_rule_pauses_and_releases(scenario, rule):
    bot = FakeBot(scenario=scenario)
    snap = bot.step()
    assert rule in snap["safety"]["tripped"]
    assert snap["bot"]["state"] == "paused"
    assert bot.released_all >= 1


def test_resume_refused_while_tripped():
    bot = FakeBot(scenario="black_frame")
    bot.step()
    reply = bot.handle(cmd("resume"))
    assert reply["ok"] is False


def test_estop_stops_and_releases():
    bot = FakeBot()
    reply = bot.handle(cmd("estop"))
    assert reply["ok"] and bot.state == "stopped" and bot.released_all == 1


def test_invalid_command_gets_error_reply():
    reply = FakeBot().handle({"schema_version": 1, "id": "x", "cmd": "fly"})
    assert reply["ok"] is False and reply["error"]


def test_pc_silent_dead_man_switch():
    bot = FakeBot(pc_silent_after_s=5)
    bot.last_heartbeat = time.time() - 10
    snap = bot.step()
    assert "pc_silent" in snap["safety"]["tripped"] and snap["bot"]["state"] == "paused"
