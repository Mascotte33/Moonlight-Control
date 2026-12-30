import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from mlc.hil import smoke

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "nightly-hil.yml").read_text()
STEPS = yaml.safe_load(WORKFLOW)["jobs"]["hil"]["steps"]


def _step(name: str) -> dict:
    found = [s for s in STEPS if s.get("name") == name]
    assert len(found) == 1, name
    return found[0]


def _run_step(name: str, runner_temp: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "RUNNER_TEMP": str(runner_temp)}
    return subprocess.run(  # noqa: S603 - fixed argv, script comes from the workflow under test
        ["/bin/bash", "-e", "-c", _step(name)["run"]],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _ok_agent(monkeypatch):
    monkeypatch.setattr(
        smoke, "live_mode_off", lambda url: {"check": "live_mode_off", "ok": True, "detail": "x"}
    )


def test_every_uses_line_keeps_its_tag_as_a_comment_and_no_tag_ref_remains():
    lines = [ln for ln in WORKFLOW.splitlines() if re.match(r"^\s*-?\s*uses:", ln)]
    assert len(lines) == 3
    for ln in lines:
        assert re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$", ln), ln
    assert not re.search(r"uses:\s*\S+@(v\d|main|master)", WORKFLOW)


@pytest.mark.parametrize("content", [None, "", "{}", "[]", '{"ok": true}'])
def test_require_report_fails_when_report_is_missing_or_empty(tmp_path, content):
    (tmp_path / "hil").mkdir()
    if content is not None:
        (tmp_path / "hil" / "hil-smoke.json").write_text(content)
    assert _run_step("Require smoke report", tmp_path).returncode != 0


def test_require_report_fails_when_hil_dir_was_never_created(tmp_path):
    assert _run_step("Require smoke report", tmp_path).returncode != 0


def test_serial_open_error_writes_no_report_and_the_report_step_fails(tmp_path, monkeypatch):
    _ok_agent(monkeypatch)
    monkeypatch.setattr(
        smoke, "port_free", lambda port: {"check": "x", "ok": True, "detail": "x", "reason": None}
    )
    out = tmp_path / "hil"
    with pytest.raises(Exception) as exc:  # noqa: PT011 - any serial open error type
        smoke.main(["--port", "/dev/null", "--out", str(out), "--skip-session-checks"])
    assert not isinstance(exc.value, SystemExit)
    assert not (out / "hil-smoke.json").exists()
    assert _run_step("Require smoke report", tmp_path).returncode != 0


def test_unplugged_arduino_still_writes_a_failing_report_that_passes_the_report_step(
    tmp_path, monkeypatch
):
    _ok_agent(monkeypatch)
    out = tmp_path / "hil"
    with pytest.raises(SystemExit) as exc:
        smoke.main(
            ["--port", str(tmp_path / "missing"), "--out", str(out), "--skip-session-checks"]
        )
    assert exc.value.code == 1
    report = json.loads((out / "hil-smoke.json").read_text())
    assert report["ok"] is False and report["firmware"] == []
    assert _run_step("Require smoke report", tmp_path).returncode == 0


def test_stop_agent_kills_the_recorded_agent_and_tolerates_a_dead_one(tmp_path):
    hil = tmp_path / "hil"
    hil.mkdir()
    proc = subprocess.Popen(["sleep", "60"])  # noqa: S607 - test helper process
    try:
        (hil / "agent.pid").write_text(str(proc.pid))
        assert _run_step("Stop agent", tmp_path).returncode == 0
        deadline = time.monotonic() + 5
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert proc.poll() is not None
        assert (hil / "journal.log").exists()
        assert _run_step("Stop agent", tmp_path).returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()


def test_stop_agent_succeeds_when_agent_never_started(tmp_path):
    assert _run_step("Stop agent", tmp_path).returncode == 0


def test_evidence_folder_is_non_empty_on_every_failure_after_the_agent_starts(tmp_path):
    start = _step("Start agent on 127.0.0.1")["run"]
    assert start.index('mkdir -p "$RUNNER_TEMP/hil"') < start.index("agent.log")
    hil = tmp_path / "hil"
    hil.mkdir()
    assert _run_step("Stop agent", tmp_path).returncode == 0
    assert any(hil.iterdir())


@pytest.mark.parametrize(
    ("status", "upload_runs"),
    [("success", False), ("failure", True), ("cancelled", True)],
)
def test_upload_condition_covers_failure_timeout_and_cancel_but_not_success(status, upload_runs):
    cond = _step("Upload logs")["if"]
    env = {"failure()": status == "failure", "cancelled()": status == "cancelled"}
    terms = [t.strip() for t in cond.split("||")]
    assert set(terms) == set(env)
    assert any(env[t] for t in terms) is upload_runs
    assert _step("Stop agent")["if"] == "always()"
    assert _step("Require smoke report")["if"] == "always()"
