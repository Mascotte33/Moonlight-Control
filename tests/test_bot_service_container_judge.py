import sys
from pathlib import Path

import pytest

CHECKS = Path(__file__).resolve().parents[1] / "infra" / "ansible" / "tests"
sys.path.insert(0, str(CHECKS))

from check_bot_service_in_container import judge  # noqa: E402  (module lives outside the package)

RELEASED = "moonlight-release-inputs: /var/lib/mlc-fw/moonlight-arduino: released all inputs"
STATE = {"ActiveState": "active", "NRestarts": "0"}


def stop(releases: int = 1) -> dict:
    return {
        "active": True,
        "pinging_bot_outlives_watchdog": STATE,
        "inactive_after_stop": True,
        "releases": releases,
    }


def seen(release_lines: int = 9, unit_lines: int = 9) -> dict:
    restart = {
        "restarted": True,
        "after_restart": STATE,
        "releases_before_stop": 1,
        "releases_total": 2,
    }
    return {
        "first_run": {"rc": 0, "changed": 4},
        "second_run": {"rc": 0, "changed": 0},
        "live_exec_start_run": {"rc": 2},
        "after_install": {"ActiveState": "inactive", "UnitFileState": "static"},
        "serial_after_install": [],
        "stop": stop(),
        "busy_journal_stop": stop(),
        "crash": restart,
        "watchdog": dict(restart),
        "crashloop": {"gave_up": True, "final": {}, "starts": 3, "releases": 3},
        "serial": ["X"] * 9,
        "journal": [RELEASED] * unit_lines
        + [
            "moonlight-bot.service: Watchdog timeout (limit 2s)!",
            "moonlight-bot.service: Start request repeated too quickly.",
        ],
        "release_journal": [RELEASED] * release_lines,
    }


def test_all_checks_pass_when_every_release_is_logged():
    assert all(judge(seen()).values())


def test_release_logged_without_unit_metadata_still_counts():
    checks = judge(seen(unit_lines=8))
    assert checks["release script logs each release"]
    assert all(checks.values())


@pytest.mark.parametrize("release_lines", [8, 10])
def test_missing_or_extra_release_line_fails_only_that_check(release_lines):
    checks = judge(seen(release_lines=release_lines))
    assert not checks["release script logs each release"]
    assert all(ok for check, ok in checks.items() if check != "release script logs each release")


def test_release_journal_counts_only_release_lines():
    data = seen()
    data["release_journal"] = [RELEASED] * 8 + [
        "moonlight-release-inputs: /var/lib/mlc-fw/moonlight-arduino: no reply within 2 s; "
        "inputs NOT released"
    ]
    assert not judge(data)["release script logs each release"]


def test_busy_journal_stop_without_release_fails():
    data = seen()
    data["busy_journal_stop"] = stop(releases=0)
    assert not judge(data)["stop while journald is busy releases all inputs"]
