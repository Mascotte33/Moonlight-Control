import json
import os
import pty
import select
import signal
import subprocess
import sys
import time
import tty
from pathlib import Path

import pytest
from test_hil_smoke_cli import state_server

from mlc.hil.report_check import main as report_check_main
from mlc.hil.report_check import report_problems
from mlc.hil.sigterm import TerminatedError, sigterm_raises
from mlc.sim.fake_arduino import FirmwareEmulator

SAFE_STATE = {"status": "ok", "snapshot": {"bot": {"live_mode": False}}}


@pytest.fixture
def agent():
    server = state_server(SAFE_STATE)
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _signal_during_smoke(agent, out, sig, signal_on):
    master, slave = pty.openpty()
    tty.setraw(master)
    emu = FirmwareEmulator()
    emu.process_line("D shift+w")
    assert emu.anything_held
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        [
            sys.executable,
            "-m",
            "mlc.hil.smoke",
            "--port",
            os.ttyname(slave),
            "--agent",
            agent,
            "--out",
            str(out),
            "--timeout",
            "3",
            "--skip-session-checks",
        ],
        env={**os.environ, "MLC_LIVE_MODE": "false"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    seen, buf, signalled = [], b"", False
    deadline = time.monotonic() + 20
    try:
        while proc.poll() is None and time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.1)
            if not ready:
                continue
            buf += os.read(master, 64)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode().strip()
                seen.append(line)
                if line == signal_on and not signalled:
                    proc.send_signal(sig)
                    signalled = True
                    continue
                os.write(master, (emu.process_line(line) + "\n").encode())
        output = proc.communicate(timeout=10)[0]
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)
        os.close(slave)
    assert signalled, seen
    return seen, emu, proc.returncode, output


@pytest.mark.parametrize(
    ("sig", "code", "marker"),
    [
        (signal.SIGTERM, {1}, "TerminatedError"),
        (signal.SIGINT, {130, -signal.SIGINT}, "KeyboardInterrupt"),
    ],
)
@pytest.mark.parametrize(
    ("signal_on", "expected_lines"),
    [("X", ["X", "X"]), ("P", ["X", "P", "X"]), ("Q", ["X", "P", "Q", "X"])],
)
def test_signal_at_any_step_releases_a_held_key_over_the_real_pty(
    agent, tmp_path, sig, code, marker, signal_on, expected_lines
):
    seen, emu, rc, output = _signal_during_smoke(agent, tmp_path / "out", sig, signal_on)
    assert seen == expected_lines
    assert not emu.anything_held
    assert rc in code
    assert marker in output
    assert set(seen) <= {"X", "P", "Q"}


def test_signal_run_leaves_no_report_so_the_report_step_fails(agent, tmp_path):
    out = tmp_path / "out"
    _signal_during_smoke(agent, out, signal.SIGTERM, "P")
    report = out / "hil-smoke.json"
    assert not report.exists()
    assert report_problems(report)


def test_sigterm_handler_is_not_left_installed_after_a_signalled_run():
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(TerminatedError), sigterm_raises():
        os.kill(os.getpid(), signal.SIGTERM)
    assert signal.getsignal(signal.SIGTERM) is before


def _write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "hil-smoke.json"
    path.write_text(content)
    return path


GOOD = {"ok": True, "released": True, "checks": [{"check": "c", "ok": True}], "firmware": []}


@pytest.mark.parametrize(
    "content",
    [
        "{}",
        "[]",
        "null",
        "0",
        '"report"',
        "not json",
        json.dumps({**GOOD, "ok": 1}),
        json.dumps({**GOOD, "released": "true"}),
        json.dumps({**GOOD, "checks": {}}),
        json.dumps({**GOOD, "checks": []}),
        json.dumps({**GOOD, "firmware": None}),
        json.dumps({k: v for k, v in GOOD.items() if k != "firmware"}),
    ],
)
def test_report_check_cli_rejects_malformed_reports(tmp_path, capsys, content):
    with pytest.raises(SystemExit) as exc:
        report_check_main([str(_write(tmp_path, content))])
    assert exc.value.code == 1
    assert "FAIL" in capsys.readouterr().out


def test_report_check_cli_needs_exactly_one_path(tmp_path):
    with pytest.raises(SystemExit) as exc:
        report_check_main([])
    assert exc.value.code not in (0, None)


def test_report_check_cli_accepts_the_timeout_report_written_by_the_real_smoke(agent, tmp_path):
    master, slave = pty.openpty()
    try:
        r = subprocess.run(  # noqa: S603 - fixed argv
            [
                sys.executable,
                "-m",
                "mlc.hil.smoke",
                "--port",
                os.ttyname(slave),
                "--agent",
                agent,
                "--out",
                str(tmp_path),
                "--timeout",
                "0.3",
                "--skip-session-checks",
            ],
            env={**os.environ, "MLC_LIVE_MODE": "false"},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        sent = os.read(master, 100)
    finally:
        os.close(master)
        os.close(slave)
    assert r.returncode == 1
    assert sent == b"X\nX\n"
    report = json.loads((tmp_path / "hil-smoke.json").read_text())
    assert report["ok"] is False and report["firmware"][-1]["sent"] == "X"
    with pytest.raises(SystemExit) as exc:
        report_check_main([str(tmp_path / "hil-smoke.json")])
    assert exc.value.code == 0
