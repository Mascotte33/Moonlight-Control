import copy
import sys
from pathlib import Path

import pytest

CHECKS = Path(__file__).resolve().parents[1] / "infra" / "ansible" / "tests"
sys.path.insert(0, str(CHECKS))

from check_agent_service_in_container import RELEASES, TOKEN, judge  # noqa: E402  (module lives outside the package)

FIRST, SECOND = "a" * 40, "b" * 40
ENV = "/etc/moonlight-control/mlc-agent.env"


def state(current: str, previous: str, pid: str, restarts: str = "0") -> dict:
    return {
        "current": f"{RELEASES}/{current}",
        "previous": f"{RELEASES}/{previous}" if previous else "",
        "unit": {"ActiveState": "active", "MainPID": pid, "NRestarts": restarts},
        "health_tailscale": "200",
        "health_loopback": "URLError",
        "agent_cwd": f"{RELEASES}/{current}",
    }


def ok_play(changed: int) -> dict:
    return {"rc": 0, "changed": changed, "token_shown": False, "output": []}


def refused_play() -> dict:
    return {"rc": 2, "changed": None, "token_shown": False, "output": []}


def seen() -> dict:
    keys = (
        "bind_any",
        "bind_empty",
        "ref_branch",
        "token_short",
        "rollback_without_release",
        "tailscale_empty",
        "tailscale_any",
    )
    return {
        "first_sha": FIRST,
        "second_sha": SECOND,
        "refusals": {**{k: refused_play() for k in keys}, "nothing_installed": True},
        "check_install": ok_play(16),
        "check_changed_nothing": True,
        "install": ok_play(16),
        "after_install": state(FIRST, "", "100"),
        "rerun": ok_play(0),
        "after_rerun": state(FIRST, "", "100"),
        "unit_text": f"EnvironmentFile={ENV}\nRestart=on-failure\n",
        "env_stat": "600 bot bot",
        "env_bind": "MLC_BIND=100.100.7.7",
        "env_has_token": True,
        "release_owner": "root",
        "enabled": "enabled",
        "upgrade": ok_play(7),
        "after_upgrade": state(SECOND, FIRST, "200"),
        "rollback": ok_play(5),
        "after_rollback": state(FIRST, SECOND, "300"),
        "crash": {
            "before": {"NRestarts": "0"},
            "restarted": True,
            "after": state(FIRST, SECOND, "400", "1"),
        },
    }


def failing(data: dict) -> set[str]:
    return {check for check, ok in judge(data).items() if not ok}


def test_all_checks_pass_on_a_good_run():
    assert failing(seen()) == set()


@pytest.mark.parametrize(
    ("path", "value", "check"),
    [
        (("check_install", "rc"), 2, "a --check run on a fresh host passes and installs nothing"),
        (
            ("check_changed_nothing",),
            False,
            "a --check run on a fresh host passes and installs nothing",
        ),
        (("refusals", "bind_any", "rc"), 0, "any-address bind is refused"),
        (("refusals", "tailscale_empty", "rc"), 0, "empty tailscale ip is refused"),
        (("refusals", "nothing_installed"), False, "refused runs change nothing"),
        (("after_install", "health_loopback"), "200", "agent answers on the Tailscale IP only"),
        (("rerun", "changed"), 1, "second run reports changed=0"),
        (("after_rerun", "unit", "MainPID"), "101", "second run reports changed=0"),
        (("env_stat",), "644 bot bot", "token lives only in the 0600 env file"),
        (("env_bind",), "MLC_BIND=" + ".".join("0000"), "token lives only in the 0600 env file"),
        (("enabled",), "static", "unit restarts on failure and starts at boot"),
        (("upgrade", "token_shown"), True, "token never reaches the play output"),
        (("release_owner",), "bot", "release is root-owned"),
        (("after_upgrade", "unit", "MainPID"), "100", "new ref switches current and restarts"),
        (
            ("after_upgrade", "agent_cwd"),
            f"{RELEASES}/{FIRST}",
            "new ref switches current and restarts",
        ),
        (
            ("after_rollback", "current"),
            f"{RELEASES}/{SECOND}",
            "rollback returns to the previous sha and restarts",
        ),
        (
            ("after_rollback", "unit", "MainPID"),
            "200",
            "rollback returns to the previous sha and restarts",
        ),
        (("crash", "restarted"), False, "a crashed agent is restarted"),
    ],
)
def test_each_broken_outcome_fails_its_check(path, value, check):
    data = copy.deepcopy(seen())
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert check in failing(data)


def test_token_in_the_unit_fails():
    data = seen()
    data["unit_text"] += f"Environment=MLC_TOKEN={TOKEN}\n"
    assert failing(data) == {"token lives only in the 0600 env file"}
