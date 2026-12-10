import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
STEPS = yaml.safe_load((ROOT / ".github" / "workflows" / "nightly-hil.yml").read_text())["jobs"]


def load_mlc_verify():
    loader = SourceFileLoader("mlc_verify_229", str(ROOT / "verify" / "scripts" / "mlc-verify"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def test_nightly_checks_the_dashboard_after_the_firmware_smoke_while_the_agent_runs():
    steps = next(iter(STEPS.values()))["steps"]
    names = [s.get("name") for s in steps]
    index = names.index("Dashboard smoke against the running agent")
    assert names.index("Firmware smoke against the attached Arduino") < index
    assert index < names.index("Stop agent")
    assert steps[index]["if"] == "${{ !cancelled() }}"
    assert steps[index]["run"] == (
        'uv run python -m mlc.hil.dashboard_check "http://127.0.0.1:$MLC_PORT"'
    )


@pytest.mark.parametrize(("served", "code"), [(True, 0), (False, 1)])
def test_doctor_fails_when_the_dashboard_is_not_served(monkeypatch, served, code):
    mv = load_mlc_verify()
    monkeypatch.setattr(mv, "meta", dict)
    for check in ("alive", "health_ok", "state_fresh"):
        monkeypatch.setattr(mv, check, lambda m: True)
    monkeypatch.setattr(mv, "dashboard_served", lambda m: served)
    with pytest.raises(SystemExit) as exit_info:
        mv.doctor()
    assert exit_info.value.code == code


def fake_pass(mv, monkeypatch, tmp_path, estop_outcome):
    (tmp_path / "run").mkdir()
    login = {
        "wrong_token_error": "Wrong token",
        "bot_status": "ok",
        "session_storage_has_token": True,
        "local_storage_items": 0,
        "cookies": "",
        "token_in_urls": False,
        "token_in_console": False,
        "token_in_agent_log": False,
    }
    released = ["X -> OK"]
    clicks = {
        "steps": [
            {"button": b, "outcome": "confirmed", "bot_state": s, "firmware_lines_after_click": f}
            for b, s, f in (
                ("pause", "paused", released),
                ("resume", "running", []),
                ("stop", "stopped", released),
            )
        ]
    }
    monkeypatch.setattr(mv, "EVIDENCE", tmp_path)
    monkeypatch.setattr(mv, "meta", lambda: {"run_id": "run"})
    monkeypatch.setattr(mv, "dashboard", lambda name: login)
    monkeypatch.setattr(mv, "controls", lambda name: clicks)
    monkeypatch.setattr(
        mv,
        "estop",
        lambda name: {"outcome": estop_outcome, "firmware_lines_after_click": released},
    )
    monkeypatch.setattr(mv, "panels", lambda name: {"logs": {"outcome": "ok"}})
    monkeypatch.setattr(mv, "dashboard_freshness", lambda name: None)


@pytest.mark.parametrize(("outcome", "code"), [("confirmed", 0), ("failed", 1)])
def test_dashboard_all_exit_code_follows_the_outcomes(monkeypatch, tmp_path, outcome, code):
    mv = load_mlc_verify()
    fake_pass(mv, monkeypatch, tmp_path, outcome)
    with pytest.raises(SystemExit) as exit_info:
        mv.dashboard_all("release")
    assert exit_info.value.code == code
    assert (tmp_path / "run" / "release.json").exists()


def test_dashboard_served_is_false_when_nothing_answers():
    assert load_mlc_verify().dashboard_served({"port": 1}) is False
