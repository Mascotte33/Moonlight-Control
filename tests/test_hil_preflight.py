import os

import pytest

from mlc.hil.preflight import (
    live_mode_off,
    modemmanager_off,
    port_present,
    run_command,
    screen_unlocked,
)


def runner(responses):
    def run(argv):
        return responses.get(" ".join(argv), "")

    return run


def sessions(*items):
    responses = {
        "loginctl list-sessions --no-legend": "\n".join(
            f"{sid} 1000 kamil seat0" for sid, _, _ in items
        )
    }
    for sid, typ, locked in items:
        responses[f"loginctl show-session {sid} -p Type -p LockedHint"] = (
            f"Type={typ}\nLockedHint={locked}\n"
        )
    return runner(responses)


def test_port_missing_fails(tmp_path):
    result = port_present(str(tmp_path / "nope"))
    assert result["ok"] is False
    assert "udev" in result["detail"]


def test_port_regular_file_fails(tmp_path):
    f = tmp_path / "file"
    f.write_text("")
    assert port_present(str(f))["ok"] is False


def test_port_char_device_passes():
    master, slave = os.openpty()
    try:
        assert port_present(os.ttyname(slave))["ok"] is True
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize(
    ("state", "ok"), [("active\n", False), ("inactive\n", True), ("", True), ("failed", True)]
)
def test_modemmanager(state, ok):
    assert modemmanager_off(runner({"systemctl is-active ModemManager": state}))["ok"] is ok


def test_unlocked_x11_session_passes():
    assert screen_unlocked(sessions(("2", "x11", "no"), ("c1", "tty", "no")))["ok"] is True


def test_locked_x11_session_fails():
    result = screen_unlocked(sessions(("2", "x11", "yes")))
    assert result["ok"] is False
    assert "blind" in result["detail"]


def test_no_x11_session_fails():
    assert screen_unlocked(sessions(("c1", "tty", "no")))["ok"] is False


def test_missing_loginctl_fails_closed():
    assert (
        screen_unlocked(runner({"loginctl list-sessions --no-legend": "error: not found"}))["ok"]
        is False
    )


def test_run_command_reports_missing_binary():
    assert run_command(["/nonexistent/mlc-binary"]).startswith("error:")


def fetch_returning(state):
    return lambda url: state


@pytest.mark.parametrize("env", [{}, {"MLC_LIVE_MODE": "true"}, {"MLC_LIVE_MODE": "False"}])
def test_live_mode_env_must_be_exactly_false(env):
    assert (
        live_mode_off("http://127.0.0.1:1", fetch_returning({"status": "no_bot"}), env)["ok"]
        is False
    )


def test_live_mode_false_with_no_bot_passes():
    state = {"status": "no_bot", "snapshot": None}
    assert (
        live_mode_off("http://127.0.0.1:1", fetch_returning(state), {"MLC_LIVE_MODE": "false"})[
            "ok"
        ]
        is True
    )


def test_bot_reporting_live_mode_true_fails():
    state = {"status": "ok", "snapshot": {"bot": {"live_mode": True}}}
    result = live_mode_off("http://127.0.0.1:1", fetch_returning(state), {"MLC_LIVE_MODE": "false"})
    assert result["ok"] is False


def test_unreachable_agent_fails():
    def boom(url):
        raise ConnectionRefusedError(url)

    assert live_mode_off("http://127.0.0.1:1", boom, {"MLC_LIVE_MODE": "false"})["ok"] is False
