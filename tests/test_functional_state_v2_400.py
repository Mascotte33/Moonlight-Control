import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from conformance_bot import StubBot
from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.conformance.cli import main
from mlc.contract import ContractError, validate
from mlc.sim.fake_bot import SCENARIOS, FakeBot, write_state_file

REPO = Path(__file__).resolve().parents[1]
TOKEN = "v2-" + "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_stream_follows_a_bot_upgrade_a_bad_snapshot_and_a_rollback(tmp_path):
    path = tmp_path / "state.json"
    old, new = FakeBot(scenario="old_bot").step(), FakeBot().step()
    bad = {**new, "character": {**new["character"], "stamina_minutes": 2521}}
    mixed = {**old, "supplies_low": False}
    write_state_file(path, old)
    client = TestClient(create_app(path, token=TOKEN, stream_interval_s=0.01))
    invalid = {"status": "invalid", "snapshot": None}
    with client.websocket_connect("/ws/state", headers=AUTH) as ws:
        assert ws.receive_json() == {"status": "ok", "snapshot": old}
        for snap, expected in (
            (new, {"status": "ok", "snapshot": new}),
            (bad, invalid),
            (old, {"status": "ok", "snapshot": old}),
            (mixed, invalid),
            (new, {"status": "ok", "snapshot": new}),
        ):
            write_state_file(path, snap)
            assert ws.receive_json() == expected
            assert client.get("/state", headers=AUTH).json() == expected


@pytest.mark.parametrize("field", ["character", "supplies_low"])
def test_each_new_field_may_be_absent_on_its_own(field):
    snap = FakeBot().step()
    del snap[field]
    assert validate("state", snap) is snap


@pytest.mark.parametrize("field", ["level", "stamina_minutes", "experience", "account"])
@pytest.mark.parametrize("value", ["", [], {}, float("-inf"), -0.5])
def test_other_wrong_types_name_the_field(field, value):
    snap = FakeBot().step()
    snap["character"][field] = value
    with pytest.raises(ContractError, match=f"character/{field}"):
        validate("state", snap)


@pytest.mark.parametrize("value", [[], "x", 1, True])
def test_character_that_is_not_an_object_is_refused(value):
    with pytest.raises(ContractError, match="character"):
        validate("state", {**FakeBot().step(), "character": value})


@pytest.mark.parametrize(
    ("scenario", "change"),
    [
        ("hunt", {"character": {"level": 0}}),
        ("hunt", {"character": {"login": "x"}}),
        ("hunt", {"supplies_low": 1}),
        ("old_bot", {"character": None}),
        ("old_bot", {"supplies_low": True}),
        ("hunt", {"schema_version": 3}),
    ],
)
def test_conformance_fails_a_bot_breaking_its_version_and_leaves_it_paused(
    capsys, ipc_root, scenario, change
):
    with StubBot(
        ipc_root,
        FakeBot(scenario=scenario),
        publish=lambda snap: json.dumps({**snap, **change}).encode(),
    ) as stub:
        code = main([*stub.args, "--timeout", "0.4"])
    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL  published snapshot" in out and next(iter(change)) in out
    assert "Traceback" not in out
    assert stub.bot.state == "paused" and stub.commands()[-1] == "pause"


@pytest.mark.parametrize("version", [1, 2])
def test_conformance_still_sees_live_mode_in_both_versions(capsys, ipc_root, version):
    scenario = "old_bot" if version == 1 else "hunt"

    def live(snap):
        assert snap["schema_version"] == version
        return json.dumps({**snap, "bot": {**snap["bot"], "live_mode": True}}).encode()

    with StubBot(ipc_root, FakeBot(scenario=scenario), publish=live) as stub:
        assert main([*stub.args, "--timeout", "0.4"]) != 0
    assert "resume" not in stub.commands()


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("cmd", ["pause", "stop", "estop"])
def test_stop_paths_send_x_and_refuse_version_2_commands(scenario, cmd):
    sent = []
    bot = FakeBot(scenario=scenario, release_inputs=lambda: sent.append("X"))
    bot.step()
    before, state = len(sent), bot.state
    request = {"id": "t", "cmd": cmd}
    assert bot.handle({"schema_version": 2, **request})["ok"] is False
    assert (len(sent), bot.state) == (before, state)
    assert bot.handle({"schema_version": 1, **request})["ok"] is True
    assert len(sent) == before + 1
    snap = bot.step()
    assert snap["bot"]["state"] == ("paused" if cmd == "pause" else "stopped")
    assert snap["bot"]["live_mode"] is False


def test_installed_wheel_validates_both_versions(tmp_path):
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [shutil.which("uv"), "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=100,
    )
    site = tmp_path / "site"
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as wheel:
        wheel.extractall(site)
    code = (
        "import json, sys, mlc.contract as c; from mlc.sim.fake_bot import FakeBot; "
        "v = [c.validate('state', FakeBot(scenario=s).step())['schema_version'] "
        "for s in ('old_bot', 'hunt', 'skills_closed')]; "
        "print(json.dumps([c.__file__, str(c._schema_dir()), v]))"
    )
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(site)},
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    module, schemas, versions = json.loads(done.stdout)
    assert Path(module).is_relative_to(site)
    assert Path(schemas) == site / "mlc" / "contract_schemas"
    assert versions == [1, 2, 2]


def test_a_version_2_snapshot_goes_stale_when_the_bot_dies(tmp_path):
    path = tmp_path / "state.json"
    snap = FakeBot(scenario="skills_closed").step(now=time.time() - 60)
    write_state_file(path, snap)
    client = TestClient(create_app(path, token=TOKEN))
    assert client.get("/health").json()["bot"] == "stale"
    assert client.get("/state", headers=AUTH).json() == {"status": "stale", "snapshot": snap}
