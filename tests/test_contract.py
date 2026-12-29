import json
from pathlib import Path

import pytest

from mlc.contract import ContractError, validate
from mlc.sim.fake_bot import FakeBot

CONTRACT = Path(__file__).resolve().parents[1] / "contract"
CHARACTER = {"level": 87, "stamina_minutes": 2400, "experience": 9_000_000, "account": 1}


def snapshot(version, **extra):
    snap = FakeBot(scenario="old_bot").step()
    return {**snap, "schema_version": version, **extra}


def test_fake_snapshot_is_valid():
    validate("state", FakeBot().step())


def test_wrong_version_rejected():
    snap = FakeBot().step()
    snap["schema_version"] = 3
    with pytest.raises(ContractError, match="schema_version"):
        validate("state", snap)


def test_unknown_field_rejected():
    snap = FakeBot().step()
    snap["bot"]["surprise"] = 1
    with pytest.raises(ContractError):
        validate("state", snap)


def test_command_and_reply():
    validate("command", {"schema_version": 1, "id": "a", "cmd": "pause"})
    with pytest.raises(ContractError):
        validate("command", {"schema_version": 1, "id": "a", "cmd": "fly"})


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"character": CHARACTER, "supplies_low": True},
        {"character": CHARACTER, "supplies_low": False},
        {"character": dict.fromkeys(CHARACTER), "supplies_low": None},
        {"character": None},
        {"character": {}},
        *({"character": {key: value}} for key, value in CHARACTER.items()),
        {"character": {"level": 1, "stamina_minutes": 0, "experience": 0, "account": 0}},
        {"character": {"stamina_minutes": 2520}},
    ],
)
def test_version_2_accepts_character_and_supplies(extra):
    snap = snapshot(2, **extra)
    before = json.dumps(snap)
    assert validate("state", snap) is snap
    assert json.dumps(snap) == before


def test_version_1_is_accepted_without_the_new_fields():
    snap = snapshot(1)
    assert "character" not in snap and "supplies_low" not in snap
    assert validate("state", snap) is snap


@pytest.mark.parametrize(
    "extra", [{"character": CHARACTER}, {"character": None}, {"supplies_low": None}]
)
def test_version_1_refuses_the_new_fields(extra):
    with pytest.raises(ContractError, match=next(iter(extra))):
        validate("state", snapshot(1, **extra))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        *(("level", v) for v in (0, -1, 1.5, "87", True, float("nan"), float("inf"))),
        *(("stamina_minutes", v) for v in (-1, 2521, 10.5, "2400", False, float("nan"))),
        *(("experience", v) for v in (-1, 0.5, "9", True, float("inf"))),
        *(("account", v) for v in (-1, 0.5, "main", False)),
    ],
)
def test_bad_character_value_is_refused_naming_the_field(field, value):
    with pytest.raises(ContractError, match=f"character/{field}"):
        validate("state", snapshot(2, character={**CHARACTER, field: value}))


@pytest.mark.parametrize("value", [0, 1, "true", [], {}])
def test_bad_supplies_low_is_refused_naming_the_field(value):
    with pytest.raises(ContractError, match="supplies_low"):
        validate("state", snapshot(2, supplies_low=value))


def test_extra_key_in_character_is_refused_naming_it():
    with pytest.raises(ContractError, match="character.*'login'"):
        validate("state", snapshot(2, character={**CHARACTER, "login": "x"}))


@pytest.mark.parametrize("version", [0, 3, -1, 1.5, "1", "2", True, False, None, [2], {}])
def test_other_state_versions_are_refused(version):
    with pytest.raises(ContractError, match="schema_version"):
        validate("state", snapshot(version))


def test_missing_state_version_is_refused():
    snap = snapshot(2)
    del snap["schema_version"]
    with pytest.raises(ContractError, match="schema_version"):
        validate("state", snap)


def test_commands_and_replies_stay_at_version_1():
    messages = {"command": {"id": "a", "cmd": "pause"}, "reply": {"id": "a", "ok": True}}
    for kind, message in messages.items():
        validate(kind, {"schema_version": 1, **message})
        with pytest.raises(ContractError, match="schema_version 2"):
            validate(kind, {"schema_version": 2, **message})


def test_version_2_is_version_1_plus_the_two_optional_fields():
    v1, v2 = (json.loads((CONTRACT / f"state.v{n}.schema.json").read_text()) for n in (1, 2))
    assert v2["properties"].pop("character") and v2["properties"].pop("supplies_low")
    assert v2.pop("$id") == "moonlight-control/state.v2" and v1.pop("$id")
    assert v2["properties"].pop("schema_version") == {"const": 2}
    assert v1["properties"].pop("schema_version") == {"const": 1}
    assert v2 == v1
