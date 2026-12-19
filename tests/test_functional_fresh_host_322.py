import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "infra" / "ansible" / "tests"
sys.path.insert(0, str(CHECKS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_fresh_host_in_container as fresh  # noqa: E402  (module lives outside the package)
from test_fresh_host_container_judge import seen  # noqa: E402  (shared good-run fixture)

SCRIPT = CHECKS / "check_fresh_host_in_container.py"


def failing(data: dict) -> set[str]:
    return {check for check, ok in fresh.judge(data).items() if not ok}


def family(prefix: str) -> set[str]:
    return {name for name in fresh.RULES if name.startswith(prefix)}


def test_every_family_has_a_rule_and_every_rule_names_its_family():
    assert {fam for fam, _ in fresh.RULES.values()} == set(fresh.CASES)
    for name, (fam, _) in fresh.RULES.items():
        assert name.startswith(f"{fam}: ")
    assert len(fresh.RULES) == 11


def test_a_crashed_last_laptop_fails_only_its_own_checks():
    data = seen()
    data["firmware"] = {"error": "SystemExit: container start failed"}
    assert failing(data) == family("firmware: ")


@pytest.mark.parametrize("broken", [None, "text", [], 3])
def test_a_family_that_is_not_a_dict_fails_only_itself(broken):
    data = seen()
    data["firmware"] = broken
    assert failing(data) == family("firmware: ")


def test_a_missing_family_fails_only_itself():
    data = seen()
    del data["firmware"]
    assert failing(data) == family("firmware: ")


def test_every_family_crashed_fails_every_check():
    data = {key: {"error": "boom"} for key in fresh.CASES}
    assert failing(data) == set(fresh.RULES)


def test_a_nolock_refusal_that_left_a_release_behind_fails():
    data = seen()
    data["bot"]["after_nolock"]["releases"] = ["deadbeef"]
    assert failing(data) == {
        "bot: a first install of a ref without uv.lock is refused before any change"
    }


def test_a_nolock_refusal_that_wrote_serial_fails():
    data = seen()
    data["bot"]["after_nolock"]["serial"] = ["X"]
    assert "bot: a first install of a ref without uv.lock is refused before any change" in failing(
        data
    )


def test_a_nolock_ref_that_installs_fails():
    data = seen()
    data["bot"]["nolock"] = {"rc": 0, "failed": []}
    assert failing(data) == {
        "bot: a first install of a ref without uv.lock is refused before any change"
    }


def test_a_check_run_that_links_a_release_fails():
    data = seen()
    data["bot"]["after_check"]["link_exists"] = True
    assert failing(data) == {"bot: a --check first install passes and changes nothing"}


def test_an_agent_check_run_that_installs_fails():
    data = seen()
    data["agent"]["check_changed_nothing"] = False
    assert failing(data) == {"agent: a --check first install passes and installs nothing"}


def test_a_fresh_host_with_a_bot_already_running_does_not_count_as_fresh():
    data = seen()
    data["bot"]["before"]["bot"] = "active"
    assert "bot: fresh host has the unit but no release and the bot inactive" in failing(data)


def test_the_no_bot_deploy_check_needs_the_bot_unit_absent_and_no_bot_state():
    data = seen()
    data["agent"]["bot_unit"] = 0
    assert failing(data) == {"agent: mlc-deploy first install with no bot passes its check"}
    data = seen()
    data["agent"]["state_status"] = "ok"
    assert failing(data) == {"agent: mlc-deploy first install with no bot passes its check"}
    data = seen()
    data["agent"]["deploy"]["stdout"] = ["mlc-deploy: laptop2 passed /health and /state"]
    assert failing(data) == {"agent: mlc-deploy first install with no bot passes its check"}


def test_a_first_install_with_a_previous_release_fails():
    data = seen()
    data["agent"]["after_deploy"]["previous"] = "/opt/old"
    data["bot"]["first_install"]["previous"] = "a" * 40
    assert failing(data) == {
        "agent: the first install is the deployed sha with no previous",
        "bot: a first install with the bot inactive links the release and leaves it stopped",
    }


def test_a_deploy_not_healthy_on_the_tailscale_ip_fails():
    data = seen()
    data["agent"]["after_deploy"]["health_tailscale"] = "000"
    assert failing(data) == {"agent: the first install is the deployed sha with no previous"}


def test_a_flash_that_skips_release_all_fails():
    data = seen()
    data["firmware"]["flash"]["serial"] = ["P -> PONG"]
    assert failing(data) == {
        "firmware: a flash with the bot inactive verifies and leaves it stopped"
    }


def test_a_flash_that_exits_non_zero_fails():
    data = seen()
    data["firmware"]["flash"]["rc"] = 2
    assert failing(data) == {
        "firmware: a flash with the bot inactive verifies and leaves it stopped"
    }


def test_a_check_flash_that_installs_the_hex_or_script_fails():
    for key in ("installed", "script"):
        data = seen()
        data["firmware"]["check"][key] = True
        assert failing(data) == {"firmware: a --check flash passes and touches nothing"}


def test_the_stub_systemctl_reports_inactive_and_logs_every_call():
    assert "is-active ]; then echo inactive; exit 3" in fresh.INACTIVE_SYSTEMCTL
    assert fresh.firmware.CALLS in fresh.INACTIVE_SYSTEMCTL


def test_verbs_ignores_short_and_unrelated_lines():
    calls = ["bot systemctl --user start moonlight-bot", "garbage", "bot systemctl", "x y z"]
    assert fresh.verbs(calls) == ["start"]


def test_the_laptop_is_removed_even_when_the_case_raises(monkeypatch):
    removed = []
    monkeypatch.setattr(fresh, "start_laptop", lambda: "laptop-x")
    monkeypatch.setattr(fresh, "run", lambda cmd: removed.append(cmd))

    def boom(name, work):
        assert work.is_dir()
        raise RuntimeError("docker exec failed")

    with pytest.raises(RuntimeError):
        fresh.in_laptop(boom)
    assert removed == [["docker", "rm", "-f", "laptop-x"]]


def test_main_prints_every_check_and_exits_non_zero_when_the_last_fails(monkeypatch, capsys):
    data = seen()
    data["firmware"]["flash"]["rc"] = 1
    monkeypatch.setattr(fresh, "build_image", lambda: None)
    monkeypatch.setattr(fresh, "exercise", lambda: data)
    with pytest.raises(SystemExit) as exited:
        fresh.main()
    assert exited.value.code == 1
    out, err = capsys.readouterr()
    lines = err.splitlines()
    assert len(lines) == len(fresh.RULES)
    assert (
        lines[-1] == "FAIL  firmware: a flash with the bot inactive verifies and leaves it stopped"
    )
    assert sum(line.startswith("PASS  ") for line in lines) == len(fresh.RULES) - 1
    report = json.loads(out)
    assert set(report) == {"checks", *fresh.CASES}


def test_main_exits_zero_only_when_every_check_passes(monkeypatch, capsys):
    monkeypatch.setattr(fresh, "build_image", lambda: None)
    monkeypatch.setattr(fresh, "exercise", seen)
    with pytest.raises(SystemExit) as exited:
        fresh.main()
    assert exited.value.code == 0
    assert all(json.loads(capsys.readouterr().out)["checks"].values())


def test_the_agent_inventory_targets_only_the_tailscale_ip(tmp_path, monkeypatch):
    monkeypatch.setattr(fresh, "run", lambda cmd: None)
    fresh.write_inventory("laptop", tmp_path)
    inventory = json.loads((tmp_path / "inventory.yml").read_text())
    host = inventory["all"]["children"]["laptops"]["hosts"]["laptop1"]
    assert host["ansible_host"] == fresh.agent.TAILSCALE_IP
    assert fresh.agent.TAILSCALE_IP.startswith("100.")
    assert inventory["all"]["children"]["canary"]["hosts"] == {"laptop1": {}}
    assert "0.0.0.0" not in SCRIPT.read_text()  # noqa: S104 - asserts the address is absent, binds nothing


def test_the_token_is_random_and_not_in_the_script():
    assert len(fresh.agent.TOKEN) == 48
    assert fresh.agent.TOKEN not in SCRIPT.read_text()
    assert "live_mode" not in SCRIPT.read_text()


def test_ci_runs_the_fresh_host_check_like_the_other_container_jobs():
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    job = jobs["fresh-host"]
    assert job["if"] == jobs["agent-service-role"]["if"]
    assert job["runs-on"] == jobs["agent-service-role"]["runs-on"]
    assert 0 < job["timeout-minutes"] <= 15
    assert job["steps"][-1]["run"] == (
        "uv run python infra/ansible/tests/check_fresh_host_in_container.py"
    )
    for step in job["steps"]:
        if "uses" in step:
            ref = step["uses"].split("@", 1)[1]
            assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref)
