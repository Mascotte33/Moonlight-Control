import shlex
from pathlib import Path

import yaml

GROUP_VARS = Path(__file__).resolve().parents[1] / "group_vars" / "laptops" / "bot_service.yml"


def raw() -> str:
    return yaml.safe_load(GROUP_VARS.read_text())["bot_service_exec_start"]


def exec_start() -> list[str]:
    return shlex.split(raw())


def test_workers_run_the_gui_bot_from_the_bot_users_venv_with_the_control_socket():
    assert raw().startswith(
        "/home/{{ bot_service_user }}/Moonlight/.venv/bin/python -m moonlight.gui "
    )
    assert "--control" in exec_start()


def test_worker_bot_keeps_the_dead_man_and_hp_critical_rule_on():
    argv = exec_start()
    assert argv[argv.index("--pc-silent-after") + 1] == "10"
    assert argv[argv.index("--hp-critical-below") + 1] == "30"


def test_worker_bot_opens_minimized_so_the_gui_never_covers_the_client():
    assert "--minimized" in exec_start()


def test_worker_bot_never_starts_the_loop_or_goes_live():
    argv = exec_start()
    assert "--start" not in argv
    assert not any("live" in arg.lower() for arg in argv)


def test_workers_run_the_bot_from_its_repo_root_so_it_finds_its_templates():
    values = yaml.safe_load(GROUP_VARS.read_text())
    assert values["bot_service_working_directory"] == "/home/{{ bot_service_user }}/Moonlight"
    assert raw().startswith(values["bot_service_working_directory"] + "/.venv/")
