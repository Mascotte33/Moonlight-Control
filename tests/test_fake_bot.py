import time

import pytest

from mlc.sim.fake_bot import SCENARIOS, FakeBot
from mlc.sim.fake_character import experience_for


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


def test_default_bot_sends_version_2_with_rising_experience():
    bot = FakeBot()
    snaps = [bot.step() for _ in range(5)]
    assert all(s["schema_version"] == 2 and s["supplies_low"] is False for s in snaps)
    experience = [s["character"]["experience"] for s in snaps]
    assert experience == sorted(set(experience))
    assert all(type(v) is int for v in snaps[0]["character"].values())
    assert set(snaps[0]["character"]) == {"level", "stamina_minutes", "experience", "account"}


def test_experience_stands_still_while_paused():
    bot = FakeBot()
    before = bot.step()["character"]["experience"]
    bot.handle(cmd("pause"))
    assert bot.step()["character"]["experience"] == before


def test_stamina_falls_with_uptime_and_stops_at_zero():
    bot = FakeBot(started=0.0)
    minutes = [
        bot.step(now=60.0 * m)["character"]["stamina_minutes"] for m in (0, 1, 60, 2520, 9999)
    ]
    assert minutes == [2520, 2519, 2460, 0, 0]


def test_level_follows_experience():
    bot = FakeBot()
    before = bot.step()["character"]
    bot.character.experience = experience_for(before["level"] + 1) - 1
    assert bot.step()["character"]["level"] == before["level"] + 1


def test_low_hp_scenario_reports_low_supplies():
    assert FakeBot(scenario="low_hp").step()["supplies_low"] is True


def test_skills_closed_scenario_sends_nulls():
    snap = FakeBot(scenario="skills_closed").step()
    assert snap["schema_version"] == 2 and snap["supplies_low"] is None
    assert snap["character"] == {
        "level": None,
        "stamina_minutes": None,
        "experience": None,
        "account": None,
    }


def test_old_bot_scenario_sends_version_1():
    snap = FakeBot(scenario="old_bot").step()
    assert snap["schema_version"] == 1
    assert "character" not in snap and "supplies_low" not in snap


@pytest.mark.parametrize("scenario", ["hunt", "skills_closed", "old_bot"])
@pytest.mark.parametrize(("name", "state"), [("pause", "paused"), ("estop", "stopped")])
def test_stopping_commands_release_for_every_state_version(scenario, name, state):
    bot = FakeBot(scenario=scenario)
    bot.step()
    assert bot.handle(cmd(name))["ok"] is True
    assert bot.released_all == 1 and bot.step()["bot"]["state"] == state
