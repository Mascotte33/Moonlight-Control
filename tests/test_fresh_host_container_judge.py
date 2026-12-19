import sys
from pathlib import Path

CHECKS = Path(__file__).resolve().parents[1] / "infra" / "ansible" / "tests"
sys.path.insert(0, str(CHECKS))

import check_fresh_host_in_container as fresh  # noqa: E402  (module lives outside the package)
from check_fresh_host_in_container import (  # noqa: E402  (module lives outside the package)
    LEFT_STOPPED,
    NO_LOCK,
    agent,
    bot,
    judge,
)

SHAS = [c * 40 for c in "abcd"]
FIRST = "e" * 40
UNTOUCHED = {"bot": "inactive", "serial": [], "releases": [], "link_exists": False}


def seen() -> dict:
    return {
        "bot": {
            "shas": SHAS,
            "bot_service_install": {"rc": 0},
            "before": dict(UNTOUCHED),
            "nolock": {"rc": 2, "failed": [f"fatal: {SHAS[0]} {NO_LOCK}; a release needs"]},
            "after_nolock": dict(UNTOUCHED),
            "check": {"rc": 0},
            "after_check": dict(UNTOUCHED),
            "first_install": {
                "run": {"rc": 0},
                "link": f"{bot.ROOT}/{SHAS[0]}",
                "previous": "",
                "bot": "inactive",
                "new_serial": [],
            },
        },
        "agent": {
            "first_sha": FIRST,
            "check": {"rc": 0},
            "check_changed_nothing": True,
            "deployer": {"rc": 0},
            "bot_unit": 1,
            "deploy": {
                "rc": 0,
                "stdout": ["mlc-deploy: laptop1 passed /health and /state"],
                "token_shown": False,
            },
            "after_deploy": {
                "current": f"{agent.RELEASES}/{FIRST}",
                "previous": "",
                "health_tailscale": "200",
            },
            "state_status": "no_bot",
        },
        "firmware": {
            "check": {"rc": 0, "calls": [], "installed": False, "script": False},
            "flash": {
                "rc": 0,
                "serial": ["X -> OK", "P -> PONG"],
                "calls": [
                    "bot systemctl --user is-active moonlight-bot",
                    "bot systemctl --user stop moonlight-bot",
                    "bot systemctl --user is-active moonlight-bot",
                ],
                "output": [f"moonlight-firmware-flash: moonlight-bot {LEFT_STOPPED}"],
            },
        },
    }


def failing(data: dict) -> set[str]:
    return {check for check, ok in judge(data).items() if not ok}


def test_a_good_fresh_host_run_passes():
    assert failing(seen()) == set()


def test_a_half_built_release_without_uv_lock_fails_302():
    data = seen()
    data["bot"]["nolock"] = {"rc": 2, "failed": ["error: No `uv.lock` found"]}
    data["bot"]["after_nolock"]["releases"] = [SHAS[0]]
    assert failing(data) == {
        "bot: a first install of a ref without uv.lock is refused before any change"
    }


def test_an_agent_deploy_that_rejects_no_bot_fails_303():
    data = seen()
    data["agent"]["deploy"] = {
        "rc": 1,
        "stdout": [],
        "token_shown": False,
    }
    assert failing(data) == {"agent: mlc-deploy first install with no bot passes its check"}


def test_a_check_run_that_fails_on_a_fresh_host_fails_304():
    data = seen()
    data["bot"]["check"]["rc"] = 2
    data["agent"]["check"]["rc"] = 2
    assert failing(data) == {
        "bot: a --check first install passes and changes nothing",
        "agent: a --check first install passes and installs nothing",
    }


def test_a_flash_that_starts_an_inactive_bot_fails_305():
    data = seen()
    data["firmware"]["flash"]["calls"].append("bot systemctl --user start moonlight-bot")
    data["firmware"]["flash"]["output"] = ["moonlight-firmware-flash: flashed; answered PONG"]
    assert failing(data) == {
        "firmware: a flash with the bot inactive verifies and leaves it stopped"
    }


def test_a_first_install_that_starts_the_bot_or_writes_serial_fails():
    data = seen()
    data["bot"]["first_install"]["bot"] = "active"
    data["bot"]["first_install"]["new_serial"] = ["X"]
    assert failing(data) == {
        "bot: a first install with the bot inactive links the release and leaves it stopped"
    }


def test_a_check_flash_that_runs_the_script_fails():
    data = seen()
    data["firmware"]["check"]["calls"] = ["bot systemctl --user is-active moonlight-bot"]
    assert failing(data) == {"firmware: a --check flash passes and touches nothing"}


def test_a_leaked_token_fails():
    data = seen()
    data["agent"]["deploy"]["token_shown"] = True
    assert failing(data) == {"agent: the token never reaches mlc-deploy output"}


def test_a_crashed_laptop_fails_only_its_own_checks():
    data = seen()
    data["agent"] = {"error": "RuntimeError: docker exec failed"}
    failed = failing(data)
    assert failed == {name for name in judge(data) if name.startswith("agent: ")}
    assert len(failed) == 5


def test_missing_keys_and_wrong_types_fail_instead_of_raising():
    data = seen()
    del data["bot"]["nolock"]
    data["firmware"]["flash"] = "not a dict"
    data["agent"]["deploy"]["stdout"] = None
    assert failing(data) == {
        "bot: a first install of a ref without uv.lock is refused before any change",
        "firmware: a flash with the bot inactive verifies and leaves it stopped",
        "agent: mlc-deploy first install with no bot passes its check",
    }


def test_exercise_keeps_the_other_results_when_one_case_raises(monkeypatch):
    def boom(name, work):
        raise RuntimeError("docker cp failed")

    def exits(name, work):
        sys.exit("container start failed")

    monkeypatch.setattr(fresh, "in_laptop", lambda case: case("laptop", None))
    got = fresh.exercise({"bot": boom, "agent": exits, "firmware": lambda name, work: {"ok": name}})
    assert got == {
        "bot": {"error": "RuntimeError: docker cp failed"},
        "agent": {"error": "SystemExit: container start failed"},
        "firmware": {"ok": "laptop"},
    }
