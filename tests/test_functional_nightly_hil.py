import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml
from test_hil_smoke_cli import state_server

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "nightly-hil.yml"
SAFE_STATE = {"status": "ok", "snapshot": {"bot": {"live_mode": False}}}


def smoke(port, out, agent, timeout="0.3"):
    return subprocess.run(  # noqa: S603 - fixed argv
        [
            sys.executable,
            "-m",
            "mlc.hil.smoke",
            "--port",
            port,
            "--out",
            str(out),
            "--agent",
            agent,
            "--timeout",
            timeout,
            "--skip-session-checks",
        ],
        env={**os.environ, "MLC_LIVE_MODE": "false"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_lines(fd, sink, stop_on=None, replies=None):
    buf = b""
    while True:
        try:
            chunk = os.read(fd, 64)
        except OSError:
            return
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            text = line.decode().strip()
            sink.append(text)
            if text == stop_on:
                os.close(fd)
                return
            if replies and text in replies:
                os.write(fd, (replies[text] + "\n").encode())


@pytest.fixture
def agent():
    server = state_server(SAFE_STATE)
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_agent_killed_means_serial_is_never_opened(tmp_path):
    master, slave = os.openpty()
    seen = []
    threading.Thread(target=read_lines, args=(master, seen), daemon=True).start()
    result = smoke(os.ttyname(slave), tmp_path, f"http://127.0.0.1:{free_port()}")
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert result.returncode == 1
    assert "agent unreachable" in report["checks"][0]["detail"]
    assert report["firmware"] == []
    assert seen == []


def test_silent_firmware_times_out_and_still_sends_release(tmp_path, agent):
    master, slave = os.openpty()
    seen = []
    threading.Thread(target=read_lines, args=(master, seen), daemon=True).start()
    result = smoke(os.ttyname(slave), tmp_path, agent)
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert result.returncode == 1
    assert report["released"] is False
    assert report["firmware"][0]["reply"].startswith("error: no reply")
    assert report["firmware"][-1]["sent"] == "X"
    assert seen and seen[-1] == "X"
    assert not set(seen) - {"P", "Q", "X"}


def test_arduino_lost_mid_run_fails_cleanly_with_evidence(tmp_path, agent):
    master, slave = os.openpty()
    seen = []
    threading.Thread(
        target=read_lines,
        args=(master, seen),
        kwargs={"stop_on": "Q", "replies": {"X": "OK", "P": "PONG"}},
        daemon=True,
    ).start()
    result = smoke(os.ttyname(slave), tmp_path, agent)
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert [t["reply"] for t in report["firmware"][:2]] == ["OK", "PONG"]
    assert report["firmware"][-1]["sent"] == "X"
    assert report["released"] is False


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def test_live_mode_is_asserted_before_the_agent_or_serial_are_touched():
    steps = workflow()["jobs"]["hil"]["steps"]
    names = [s.get("name", "") for s in steps]
    assert names.index("Assert live_mode is false") < names.index("Start agent on 127.0.0.1")
    assert names.index("Assert live_mode is false") < names.index(
        "Firmware smoke against the attached Arduino"
    )


def test_no_step_overrides_live_mode_bind_or_swallows_failures():
    wf = workflow()
    for job in wf["jobs"].values():
        assert "continue-on-error" not in job
        for step in job["steps"]:
            assert "continue-on-error" not in step
            env = step.get("env") or {}
            assert "MLC_LIVE_MODE" not in env and "MLC_BIND" not in env
            run = step.get("run", "")
            assert "MLC_LIVE_MODE=" not in run and "MLC_BIND=" not in run
            assert "0.0.0.0" not in run  # noqa: S104 - asserting the wildcard is absent
