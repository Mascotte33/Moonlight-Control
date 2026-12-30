import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "nightly-hil.yml"
WORKFLOW = WORKFLOW_PATH.read_text()
PARSED = yaml.safe_load(WORKFLOW)
JOB = PARSED["jobs"]["hil"]
RUN_TEXT = "\n".join(step.get("run", "") for step in JOB["steps"])


def test_workflow_passes_actionlint():
    actionlint = shutil.which("actionlint") or str(
        Path(shutil.which("python") or "").parent / "actionlint"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv
        [actionlint, str(WORKFLOW_PATH)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_nightly_schedule_and_manual_dispatch():
    on = PARSED.get("on") or PARSED[True]
    assert "workflow_dispatch" in on
    assert [item["cron"] for item in on["schedule"]]


def test_runs_only_on_the_moonlight_self_hosted_runner():
    assert JOB["runs-on"] == ["self-hosted", "linux", "moonlight"]


def test_live_mode_is_pinned_false_and_asserted():
    assert PARSED["env"]["MLC_LIVE_MODE"] == "false"
    assert 'test "$MLC_LIVE_MODE" = "false"' in RUN_TEXT
    assert not re.search(r"live_mode\W+true", WORKFLOW, re.I)
    assert "MLC_LIVE_MODE" not in yaml.safe_dump(JOB.get("env", {}))


def test_agent_binds_loopback_only():
    assert PARSED["env"]["MLC_BIND"] == "127.0.0.1"
    assert "0.0.0.0" not in WORKFLOW  # noqa: S104 - asserting the wildcard is absent, not binding to it
    assert all(host == "127.0.0.1" for host in re.findall(r"https?://([^:/\"]+)", WORKFLOW))


def test_smoke_runs_against_the_attached_arduino_without_emulator_flags():
    assert "mlc-hil-smoke" in RUN_TEXT
    assert "--skip-session-checks" not in WORKFLOW
    assert "mlc-fake-arduino" not in WORKFLOW
    assert PARSED["env"]["MLC_ARDUINO"] == "/dev/moonlight-arduino"


def test_stop_path_release_tests_run_on_the_runner():
    for name in ("test_fake_arduino.py", "test_fake_bot.py", "test_hil_firmware_smoke.py"):
        assert name in RUN_TEXT
        assert (ROOT / "tests" / name).exists()


def test_workflow_never_writes_serial_or_sends_input_itself():
    assert "/dev/tty" not in WORKFLOW
    assert not re.search(r"echo\s+[\"']?[KDUMACHR]\s", WORKFLOW)
    assert "xdotool" not in WORKFLOW


def test_every_action_is_pinned_to_a_full_commit_sha():
    uses = [s["uses"] for s in JOB["steps"] if "uses" in s]
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
    assert len(re.findall(r"^\s*-?\s*uses:", WORKFLOW, re.M)) == len(uses)


def _step_index(predicate) -> int:
    matches = [i for i, s in enumerate(JOB["steps"]) if predicate(s)]
    assert len(matches) == 1
    return matches[0]


def test_failure_uploads_logs_and_agent_is_always_stopped():
    steps = JOB["steps"]
    up = _step_index(lambda s: "upload-artifact" in s.get("uses", ""))
    upload = steps[up]
    assert upload["if"] == "failure() || cancelled()"
    assert "runner.temp" in upload["with"]["path"]
    assert upload["with"]["if-no-files-found"] == "error"
    stop = _step_index(lambda s: s.get("name") == "Stop agent")
    assert steps[stop]["if"] == "always()"
    assert "kill" in steps[stop]["run"] and "agent.pid" in steps[stop]["run"]
    smoke = _step_index(lambda s: "mlc-hil-smoke" in s.get("run", ""))
    report = _step_index(lambda s: s.get("name") == "Require smoke report")
    assert steps[report]["if"] == "always()"
    assert steps[report]["run"].strip().splitlines() == [
        'test -s "$RUNNER_TEMP/hil/hil-smoke.json"',
        'uv run python -m mlc.hil.report_check "$RUNNER_TEMP/hil/hil-smoke.json"',
    ]
    assert '--out "$RUNNER_TEMP/hil"' in steps[smoke]["run"]
    assert smoke < stop < up
    assert smoke < report < up
    assert all(not s.get("continue-on-error") for s in steps)


def test_no_secrets_and_read_only_token():
    assert "secrets." not in WORKFLOW
    assert PARSED["permissions"] == {"contents": "read"}


SMOKE_STEP = "Firmware smoke against the attached Arduino"
NOT_TESTED_STEP = "Arduino not tested, port in use or not provably free"


def _run(name, tmp_path, **env):
    step = JOB["steps"][_step_index(lambda s: s.get("name") == name)]
    return subprocess.run(  # noqa: S603 - fixed argv, script comes from the workflow under test
        ["/bin/bash", "-e", "-c", step["run"]],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            "MLC_ARDUINO": "/dev/moonlight-arduino",
            "MLC_PORT": "8787",
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("smoke_exit", "step_exit", "output"),
    [(0, 0, ""), (1, 1, ""), (2, 2, ""), (3, 0, "not_tested=not tested: port in use\n")],
)
def test_smoke_step_separates_pass_failure_and_not_tested(tmp_path, smoke_exit, step_exit, output):
    (tmp_path / "hil").mkdir()
    (tmp_path / "output").touch()
    fake = tmp_path / "uv"
    fake.write_text(f"#!/bin/sh\necho checks\necho 'not tested: port in use'\nexit {smoke_exit}\n")
    fake.chmod(0o755)
    result = _run(SMOKE_STEP, tmp_path)
    assert result.returncode == step_exit
    assert "not tested: port in use" in result.stdout
    assert (tmp_path / "output").read_text() == output


def test_not_tested_step_is_red_and_names_the_reason(tmp_path):
    index = _step_index(lambda s: s.get("name") == NOT_TESTED_STEP)
    step = JOB["steps"][index]
    assert index > _step_index(lambda s: s.get("id") == "smoke")
    assert step["if"] == "${{ !cancelled() && steps.smoke.outputs.not_tested }}"
    assert step["env"] == {"REASON": "${{ steps.smoke.outputs.not_tested }}"}
    result = _run(NOT_TESTED_STEP, tmp_path, REASON="not tested: port in use")
    assert result.returncode == 1
    assert "::error title=Nightly HIL::not tested: port in use" in result.stdout
    assert "not tested: port in use" in (tmp_path / "summary").read_text()
