import os
import sys
from functools import partial

import pytest
from test_hil_port_usage import agent, desktop, holder, pty_port, run_main, sysfs, written  # noqa: F401
from test_hil_smoke_cli import arduino, state_server  # noqa: F401
from test_nightly_hil_workflow import NOT_TESTED_STEP, SMOKE_STEP, _run

from mlc.hil import port_usage, smoke
from mlc.hil.port_usage import (
    IN_USE,
    UNKNOWN,
    only_own_open,
    own_open_counted,
    own_open_released,
    port_free,
)
from mlc.hil.report_check import report_problems


def fake_process(proc, pid, target=None):
    fds = proc / str(pid) / "fd"
    fds.mkdir(parents=True)
    (proc / str(pid) / "comm").write_text(f"proc{pid}\n")
    if target:
        (fds / "3").symlink_to(target)
    return fds


def test_workflow_step_reports_a_really_held_port_from_the_real_cli(
    pty_port,  # noqa: F811 - pytest fixture
    holder,  # noqa: F811 - pytest fixture
    agent,  # noqa: F811 - pytest fixture
    desktop,  # noqa: F811 - pytest fixture
    tmp_path,
):
    (tmp_path / "hil").mkdir()
    (tmp_path / "output").touch()
    shim = tmp_path / "uv"
    shim.write_text(f'#!/bin/sh\nshift 2\nexec "{sys.executable}" -m mlc.hil.smoke "$@"\n')
    shim.chmod(0o755)
    result = _run(
        SMOKE_STEP,
        tmp_path,
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        MLC_ARDUINO=pty_port[1],
        MLC_PORT=agent.rsplit(":", 1)[1],
        MLC_LIVE_MODE="false",
    )
    assert written(pty_port[0]) == b""
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"pid {holder.pid}" in result.stdout
    output = (tmp_path / "output").read_text()
    assert output == "not_tested=not tested: port in use\n"
    assert report_problems(tmp_path / "hil" / "hil-smoke.json") == []
    red = _run(NOT_TESTED_STEP, tmp_path, REASON=output.strip().split("=", 1)[1])
    assert red.returncode == 1
    assert "::error title=Nightly HIL::not tested: port in use" in red.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every fd directory")
def test_holder_in_the_last_process_is_found_past_unreadable_ones(pty_port, tmp_path):  # noqa: F811
    proc = tmp_path / "proc"
    fake_process(proc, 10, "/dev/null")
    fake_process(proc, 20, "/dev/pts/gone")
    hidden = fake_process(proc, 30)
    hidden.chmod(0)
    fake_process(proc, 99, pty_port[1])
    try:
        result = port_free(pty_port[1], proc, sysfs(tmp_path / "sys", pty_port[1], "0\n"))
    finally:
        hidden.chmod(0o700)
    assert (result["ok"], result["reason"]) == (False, IN_USE)
    assert "proc99 (pid 99)" in result["detail"]
    assert "proc10" not in result["detail"]


@pytest.mark.parametrize(("count", "reason"), [("1\n", IN_USE), (None, UNKNOWN)])
def test_holder_hidden_from_this_user_gets_no_byte(
    monkeypatch,
    pty_port,  # noqa: F811 - pytest fixture
    holder,  # noqa: F811 - pytest fixture
    agent,  # noqa: F811 - pytest fixture
    desktop,  # noqa: F811 - pytest fixture
    tmp_path,
    count,
    reason,
):
    proc, sys_tty = tmp_path / "proc", tmp_path / "sys"
    proc.mkdir()
    if count:
        sysfs(sys_tty, pty_port[1], count)
    monkeypatch.setattr(smoke, "port_free", partial(port_free, proc=proc, sys_tty=sys_tty))
    opened = []
    real_line = smoke.SerialLine
    monkeypatch.setattr(smoke, "SerialLine", lambda *args: opened.append(args) or real_line(*args))
    code, report = run_main(monkeypatch, tmp_path, pty_port[1], agent)
    assert written(pty_port[0]) == b""
    assert opened == []
    assert (code, report["not_tested"]) == (smoke.EXIT_NOT_TESTED, reason)


def test_process_scan_that_raises_is_not_free_and_never_opens_the_port(
    monkeypatch,
    pty_port,  # noqa: F811 - pytest fixture
    agent,  # noqa: F811 - pytest fixture
    desktop,  # noqa: F811 - pytest fixture
    tmp_path,
):
    def vanished(*args):
        raise ProcessLookupError("process ended during the scan")

    def refuse(*args):
        raise AssertionError("port opened")

    monkeypatch.setattr(port_usage, "visible_holders", vanished)
    monkeypatch.setattr(smoke, "SerialLine", refuse)
    code, report = run_main(monkeypatch, tmp_path, pty_port[1], agent)
    assert (code, report["not_tested"]) == (smoke.EXIT_NOT_TESTED, UNKNOWN)
    assert "process ended during the scan" in report["checks"][-1]["detail"]


def test_provably_free_real_port_is_still_smoked_and_released(
    monkeypatch,
    arduino,  # noqa: F811 - pytest fixture
    agent,  # noqa: F811 - pytest fixture
    tmp_path,
):
    sys_tty = sysfs(tmp_path / "sys", arduino, "0\n")
    empty_proc = tmp_path / "proc"
    empty_proc.mkdir()
    refcnt = next(sys_tty.glob("*/device/driver/module/refcnt"))

    class CountedLine(smoke.SerialLine):
        def __init__(self, *args):
            super().__init__(*args)
            refcnt.write_text("1\n")

        def close(self):
            super().close()
            refcnt.write_text("0\n")

    monkeypatch.setattr(smoke, "is_pty", lambda port: False)
    monkeypatch.setattr(smoke, "port_free", partial(port_free, proc=empty_proc, sys_tty=sys_tty))
    monkeypatch.setattr(smoke, "own_open_counted", partial(own_open_counted, sys_tty=sys_tty))
    monkeypatch.setattr(smoke, "own_open_released", partial(own_open_released, sys_tty=sys_tty))
    monkeypatch.setattr(
        smoke, "only_own_open", partial(only_own_open, proc=empty_proc, sys_tty=sys_tty)
    )
    monkeypatch.setattr(smoke, "SerialLine", CountedLine)
    code, report = run_main(monkeypatch, tmp_path, arduino, agent, "--skip-session-checks")
    assert (code, report["not_tested"], report["released"]) == (0, None, True)
    assert [t["reply"] for t in report["firmware"]] == ["OK", "PONG", "ERR", "OK"]
    assert report["checks"][-1]["check"] == "arduino_port_free"


def test_live_mode_on_with_a_held_port_is_a_failure_and_sends_nothing(
    monkeypatch,
    pty_port,  # noqa: F811 - pytest fixture
    holder,  # noqa: F811 - pytest fixture
    tmp_path,
):
    server = state_server({"status": "ok", "snapshot": {"bot": {"live_mode": True}}})
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        code, report = run_main(monkeypatch, tmp_path, pty_port[1], url)
    finally:
        server.shutdown()
    assert written(pty_port[0]) == b""
    assert (code, report["not_tested"], report["firmware"]) == (1, None, [])
    assert report["checks"][0]["detail"] == "bot reports live_mode true"


def test_workflow_smoke_step_is_red_when_a_busy_port_is_not_the_only_problem(
    pty_port,  # noqa: F811 - pytest fixture
    holder,  # noqa: F811 - pytest fixture
    agent,  # noqa: F811 - pytest fixture
    desktop,  # noqa: F811 - pytest fixture
    tmp_path,
):
    desktop(locked="yes")
    (tmp_path / "hil").mkdir()
    (tmp_path / "output").touch()
    shim = tmp_path / "uv"
    shim.write_text(f'#!/bin/sh\nshift 2\nexec "{sys.executable}" -m mlc.hil.smoke "$@"\n')
    shim.chmod(0o755)
    result = _run(
        SMOKE_STEP,
        tmp_path,
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        MLC_ARDUINO=pty_port[1],
        MLC_PORT=agent.rsplit(":", 1)[1],
        MLC_LIVE_MODE="false",
    )
    assert written(pty_port[0]) == b""
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL screen_unlocked: X11 session is locked" in result.stdout
    assert "NOT TESTED arduino_port_free: port in use" in result.stdout
    assert (tmp_path / "output").read_text() == ""
