import signal
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "infra" / "ansible" / "tests"
sys.path.insert(0, str(CHECKS))

import check_bot_service_in_container as check  # noqa: E402  (module lives outside the package)
from test_bot_service_container_judge import RELEASED, seen, stop  # noqa: E402  (shared fixture builders)

RELEASE_CHECK = "release script logs each release"
UID = "1001"


class Laptop:
    def __init__(self, fail_on: str | None = None, error: type[BaseException] = RuntimeError):
        self.calls: list[tuple[str, ...]] = []
        self.fail_on = fail_on
        self.error = error

    def __call__(self, name: str, *cmd: str) -> subprocess.CompletedProcess:
        self.calls.append(cmd)
        if self.fail_on and self.fail_on in cmd:
            raise self.error(self.fail_on)
        out = UID + "\n" if cmd[:2] == ("id", "-u") else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    def journald_signals(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "pkill"]


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(check.time, "sleep", lambda s: None)
    monkeypatch.setattr(check, "wait_for", lambda fn, timeout=20.0: True)
    monkeypatch.setattr(check, "show", lambda name: {"ActiveState": "active", "NRestarts": "0"})
    monkeypatch.setattr(check, "releases_after", lambda name, before, expected: expected)
    monkeypatch.setattr(check, "serial", lambda name: [])


def test_release_identifier_is_the_basename_of_the_installed_release_script():
    defaults = yaml.safe_load(
        (ROOT / "infra/ansible/roles/bot_service/defaults/main.yml").read_text()
    )
    unit = (ROOT / "infra/ansible/roles/bot_service/templates/moonlight-bot.service.j2").read_text()
    assert Path(defaults["bot_service_release_path"]).name == check.RELEASE_ID
    assert "SyslogIdentifier" not in unit
    assert "ExecStopPost={{ bot_service_release_path }}" in unit


def test_release_journal_query_filters_by_identifier_and_bot_uid_without_tail(monkeypatch):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)
    monkeypatch.setattr(check, "prepare", lambda name: None)
    monkeypatch.setattr(check, "play", lambda name, extra: {"rc": 0, "changed": 0})
    monkeypatch.setattr(check, "show", lambda name: {})
    monkeypatch.setattr(check, "serial", lambda name: [])
    monkeypatch.setattr(check, "scenario_stop", lambda name, journal_busy=False: {})
    monkeypatch.setattr(check, "scenario_restart", lambda name, mode: {})
    monkeypatch.setattr(check, "scenario_crashloop", lambda name: {})
    lines = [RELEASED] * 120

    def answer(name, *cmd):
        done = laptop(name, *cmd)
        if f"SYSLOG_IDENTIFIER={check.RELEASE_ID}" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines) + "\n")
        return done

    monkeypatch.setattr(check, "on_laptop", answer)
    result = check.exercise("box")
    query = next(c for c in laptop.calls if f"SYSLOG_IDENTIFIER={check.RELEASE_ID}" in c)
    assert query[0] == "journalctl"
    assert f"_UID={UID}" in query
    assert "--user" not in query and "-u" not in query
    assert not any(arg.startswith("_SYSTEMD_USER_UNIT") for arg in query)
    assert len(result["release_journal"]) == 120


def test_journald_signal_targets_the_kernel_comm_name(monkeypatch):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)
    check.journald("box", "STOP")
    assert laptop.calls == [("pkill", "-STOP", "-x", "systemd-journal")]
    assert len("systemd-journal") == 15


def test_busy_stop_freezes_then_always_thaws_journald(monkeypatch, fast):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)
    result = check.scenario_stop("box", journal_busy=True)
    assert laptop.journald_signals() == ["-STOP", "-CONT"]
    assert result["inactive_after_stop"] and result["releases"] == 1


def test_plain_stop_never_signals_journald(monkeypatch, fast):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)
    check.scenario_stop("box")
    assert laptop.journald_signals() == []


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt, subprocess.TimeoutExpired])
def test_journald_is_thawed_when_stop_raises_mid_exchange(monkeypatch, fast, error):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)

    def broken_stop(name, *args):
        if "stop" in args:
            if error is subprocess.TimeoutExpired:
                raise error("systemctl", 5)
            raise error("stop")
        return subprocess.CompletedProcess(args, 0, stdout="")

    monkeypatch.setattr(check, "user_systemctl", broken_stop)
    with pytest.raises(error):
        check.scenario_stop("box", journal_busy=True)
    assert laptop.journald_signals() == ["-STOP", "-CONT"]


def test_journald_is_thawed_when_sigterm_lands_while_waiting(monkeypatch, fast):
    laptop = Laptop()
    monkeypatch.setattr(check, "on_laptop", laptop)
    monkeypatch.setattr(check, "user_systemctl", lambda name, *a: None)

    def sigterm(fn, timeout=20.0):
        if "-STOP" in laptop.journald_signals():
            signal.raise_signal(signal.SIGTERM)
        return True

    previous = signal.signal(signal.SIGTERM, lambda s, f: (_ for _ in ()).throw(SystemExit(143)))
    try:
        monkeypatch.setattr(check, "wait_for", sigterm)
        with pytest.raises(SystemExit):
            check.scenario_stop("box", journal_busy=True)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert laptop.journald_signals() == ["-STOP", "-CONT"]


def test_unit_journal_lines_cannot_make_up_for_missing_release_journal_lines():
    data = seen(release_lines=0, unit_lines=9)
    assert not check.judge(data)[RELEASE_CHECK]


def test_release_journal_without_any_x_on_serial_fails():
    data = seen(release_lines=0)
    data["serial"] = []
    checks = check.judge(data)
    assert not checks["only X ever reaches the firmware"]


def test_not_released_line_mentions_release_but_is_not_counted():
    data = seen(release_lines=9)
    data["release_journal"].append(
        "moonlight-release-inputs: /dev/ttyACM0: no reply within 2 s; inputs NOT released"
    )
    assert check.judge(data)[RELEASE_CHECK]


def test_busy_stop_that_does_not_go_inactive_fails():
    data = seen()
    data["busy_journal_stop"] = {**stop(), "inactive_after_stop": False}
    assert not check.judge(data)["stop while journald is busy releases all inputs"]


def test_busy_stop_with_two_releases_fails():
    data = seen()
    data["busy_journal_stop"] = stop(releases=2)
    assert not check.judge(data)["stop while journald is busy releases all inputs"]


def test_judge_reports_thirteen_checks_as_the_feature_map_says():
    assert len(check.judge(seen())) == 13
    feature = (ROOT / "verify/features/infra-bot-service.md").read_text()
    assert "thirteen checks" in feature
    assert "-t moonlight-release-inputs" in feature
