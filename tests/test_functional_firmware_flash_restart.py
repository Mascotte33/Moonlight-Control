import importlib.util
import json
import signal
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
from firmware_flash_bench import Bench

REPO = Path(__file__).resolve().parents[1]

STATEFUL_SYSTEMCTL = """#!{python}
import json, os, sys
state_file = os.environ["STUB_UNIT_STATE"]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(["systemctl", *sys.argv[1:]]) + "\\n")
verb = sys.argv[-2]
state = open(state_file).read().strip() if os.path.exists(state_file) else "inactive"
if verb == "is-active":
    print(state)
    sys.exit(0 if state == "active" else 3)
if verb in ("stop", "start"):
    open(state_file, "w").write("inactive" if verb == "stop" else "active")
sys.exit(0)
"""


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def stateful(bench: Bench, initial: str) -> dict:
    stub = bench.tmp / "systemctl"
    stub.write_text(STATEFUL_SYSTEMCTL.format(python=sys.executable))
    unit = bench.tmp / "unit.state"
    unit.write_text(initial)
    return {"STUB_UNIT_STATE": str(unit)}


@pytest.mark.parametrize("before", ["active", "activating", "reloading"])
def test_bot_running_in_any_form_before_the_flash_is_started_after_it(bench, before):
    done = bench.run(STUB_BEFORE=before)
    assert done.returncode == 0, done.stderr
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active", "start"]
    assert "moonlight-bot started" in done.stdout


@pytest.mark.parametrize("before", ["inactive", "failed", "deactivating", "unknown", ""])
def test_bot_not_running_before_the_flash_is_left_stopped(bench, before):
    done = bench.run(STUB_BEFORE=before)
    assert done.returncode == 0, done.stderr
    assert "start" not in bench.systemctl_verbs()
    assert "left stopped" in done.stdout
    assert bench.firmware() == ["X -> OK", "P -> PONG"]


def test_real_systemctl_exit_codes_inactive_bot_stays_stopped(bench):
    env = stateful(bench, "inactive")
    done = bench.run(**env)
    assert done.returncode == 0, done.stderr
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    assert (bench.tmp / "unit.state").read_text() == "inactive"


def test_real_systemctl_exit_codes_active_bot_is_started_again(bench):
    env = stateful(bench, "active")
    done = bench.run(**env)
    assert done.returncode == 0, done.stderr
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active", "start"]
    assert (bench.tmp / "unit.state").read_text() == "active"


def test_retry_after_failed_flash_with_real_unit_state_leaves_bot_stopped(bench):
    env = stateful(bench, "active")
    first = bench.run(STUB_AVRDUDE="fail", **env)
    assert first.returncode == 6
    assert (bench.tmp / "unit.state").read_text() == "inactive"
    (bench.boot_dir / "ttyACM9").unlink(missing_ok=True)
    second = bench.run(**env)
    assert second.returncode == 0, second.stderr
    assert "start" not in bench.systemctl_verbs()
    assert "left stopped" in second.stdout
    assert (bench.tmp / "unit.state").read_text() == "inactive"


def test_hung_is_active_before_the_stop_does_not_start_the_bot(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "flash_305", REPO / "infra/ansible/roles/firmware_flash/files/moonlight-firmware-flash.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SYSTEMCTL_S = 0.5
    hang = tmp_path / "hang"
    hang.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(5)\n")
    hang.chmod(0o755)
    started = time.monotonic()
    assert module.was_active([str(hang)]) is False
    assert time.monotonic() - started < 3
    assert module.was_active([str(tmp_path / "missing")]) is False


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_between_pong_wait_and_start_never_starts_a_running_bot(bench, sig):
    proc = subprocess.Popen(  # noqa: S603 - test argv
        bench.argv(),
        env={**bench.env, "STUB_BEFORE": "active", "STUB_AVRDUDE": "silent"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 10
    while not bench.avrdude_calls() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert bench.avrdude_calls()
    time.sleep(0.3)
    proc.send_signal(sig)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert bench.systemctl_verbs() == ["is-active", "stop", "is-active"]
    assert bench.firmware() == ["X -> OK"]


def test_mlc_verify_firmware_flash_passes_every_case(tmp_path, monkeypatch, capsys):
    loader = SourceFileLoader("mlc_verify_305", str(REPO / "verify/scripts/mlc-verify"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    monkeypatch.setattr(module, "EVIDENCE", tmp_path)
    with pytest.raises(SystemExit) as exit_info:
        module.firmware_flash("t305")
    report = json.loads(next(tmp_path.glob("flash-*/t305/report.json")).read_text())
    assert report["checks"] == dict.fromkeys(report["checks"], True), capsys.readouterr().out
    assert exit_info.value.code == 0
