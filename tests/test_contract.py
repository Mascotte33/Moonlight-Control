import pytest

from mlc.contract import ContractError, validate
from mlc.sim.fake_bot import FakeBot


def test_fake_snapshot_is_valid():
    validate("state", FakeBot().step())


def test_wrong_version_rejected():
    snap = FakeBot().step()
    snap["schema_version"] = 2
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
