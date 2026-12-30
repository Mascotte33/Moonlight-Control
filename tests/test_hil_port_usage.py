import json
import os
import select
import subprocess
import sys

import pytest
from test_hil_smoke_cli import state_server

from mlc.hil import port_usage, smoke
from mlc.hil.port_usage import IN_USE, UNKNOWN, driver_use_count, own_open_counted, port_free

HOLD = "import os,sys; os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY); print(1, flush=True); input()"


@pytest.fixture
def pty_port():
    master, slave = os.openpty()
    path = os.ttyname(slave)
    os.close(slave)
    yield master, path
    os.close(master)


@pytest.fixture
def holder(pty_port):
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        [sys.executable, "-c", HOLD, pty_port[1]], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    proc.stdout.readline()
    yield proc
    proc.communicate(b"\n", timeout=5)


@pytest.fixture
def agent():
    server = state_server({"status": "no_bot", "snapshot": None})
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def sysfs(tmp_path, port, count):
    module = tmp_path / os.path.basename(port) / "device" / "driver" / "module"
    module.mkdir(parents=True)
    (module / "refcnt").write_text(count)
    return tmp_path


def written(master):
    try:
        return os.read(master, 1024) if select.select([master], [], [], 0.2)[0] else b""
    except OSError:
        return b""


def run_main(monkeypatch, tmp_path, port, agent, *extra):
    monkeypatch.setenv("MLC_LIVE_MODE", "false")
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        smoke.main(["--port", port, "--agent", agent, "--out", str(out), *extra])
    return exc.value.code, json.loads((out / "hil-smoke.json").read_text())


def test_port_held_by_another_process_gets_no_byte(pty_port, holder, agent, tmp_path):
    master, port = pty_port
    out = tmp_path / "out"
    argv = [sys.executable, "-m", "mlc.hil.smoke", "--port", port, "--agent", agent]
    result = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "--out", str(out)],
        env={**os.environ, "MLC_LIVE_MODE": "false"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert written(master) == b""
    assert result.returncode == smoke.EXIT_NOT_TESTED, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == "not tested: port in use"
    assert f"pid {holder.pid}" in result.stdout
    report = json.loads((out / "hil-smoke.json").read_text())
    assert (report["ok"], report["not_tested"], report["firmware"]) == (False, IN_USE, [])


def test_holder_of_another_user_is_found_through_the_driver_use_count(pty_port, tmp_path):
    empty_proc = tmp_path / "proc"
    empty_proc.mkdir()
    port = pty_port[1]
    result = port_free(port, empty_proc, sysfs(tmp_path / "sys", port, "1\n"))
    assert (result["ok"], result["reason"]) == (False, IN_USE)


def test_use_count_zero_and_no_holder_is_free(pty_port, tmp_path):
    result = port_free(pty_port[1], sys_tty=sysfs(tmp_path, pty_port[1], "0\n"))
    assert (result["ok"], result["reason"]) == (True, None)


@pytest.mark.parametrize("count", [None, "", "many", "-1\n"])
def test_unreadable_use_count_is_not_free(pty_port, tmp_path, count):
    sys_tty = tmp_path if count is None else sysfs(tmp_path, pty_port[1], count)
    assert driver_use_count(pty_port[1], sys_tty) is None
    result = port_free(pty_port[1], sys_tty=sys_tty)
    assert (result["ok"], result["reason"]) == (False, UNKNOWN)


def test_port_that_vanished_is_not_free(tmp_path):
    assert port_free(str(tmp_path / "gone"))["reason"] == UNKNOWN


def test_symlinked_port_uses_the_real_device_name(pty_port, tmp_path):
    link = tmp_path / "moonlight-arduino"
    link.symlink_to(pty_port[1])
    assert driver_use_count(str(link), sysfs(tmp_path / "sys", pty_port[1], "2\n")) == 2


def test_unknown_usage_never_opens_the_port(monkeypatch, pty_port, agent, tmp_path):
    def refuse(*args):
        raise AssertionError("port opened")

    monkeypatch.setattr(smoke, "SerialLine", refuse)
    code, report = run_main(monkeypatch, tmp_path, pty_port[1], agent)
    assert code == smoke.EXIT_NOT_TESTED
    assert report["not_tested"] == UNKNOWN


@pytest.mark.parametrize("count", ["0\n", None])
def test_use_count_that_ignores_our_own_open_is_not_trusted(
    monkeypatch, pty_port, agent, tmp_path, count
):
    sys_tty = tmp_path if count is None else sysfs(tmp_path / "sys", pty_port[1], count)
    monkeypatch.setattr(
        smoke, "port_free", lambda port: {"check": "x", "ok": True, "detail": "x", "reason": None}
    )
    monkeypatch.setattr(smoke, "own_open_counted", lambda port: own_open_counted(port, sys_tty))
    code, report = run_main(monkeypatch, tmp_path, pty_port[1], agent)
    assert written(pty_port[0]) == b""
    assert code == smoke.EXIT_NOT_TESTED
    assert (report["not_tested"], report["firmware"]) == (UNKNOWN, [])


def test_own_open_counted_accepts_a_raised_count(pty_port, tmp_path):
    assert own_open_counted(pty_port[1], sysfs(tmp_path, pty_port[1], "1\n"))["ok"] is True


def test_skip_session_checks_does_not_skip_the_port_check_on_a_real_port(
    monkeypatch, agent, tmp_path
):
    monkeypatch.setattr(
        smoke,
        "port_free",
        lambda port: {"check": "x", "ok": False, "detail": "x", "reason": port_usage.IN_USE},
    )
    code, report = run_main(monkeypatch, tmp_path, "/dev/null", agent, "--skip-session-checks")
    assert (code, report["not_tested"]) == (smoke.EXIT_NOT_TESTED, IN_USE)


def test_missing_port_stays_a_failure_and_not_a_not_tested(monkeypatch, agent, tmp_path):
    code, report = run_main(monkeypatch, tmp_path, str(tmp_path / "gone"), agent)
    assert (code, report["not_tested"]) == (1, None)
