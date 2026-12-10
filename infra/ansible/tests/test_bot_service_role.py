import configparser
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "bot_service"
BIN = Path(sys.executable).parent
EXEC_START = "/home/mascotte/moonlight/.venv/bin/moonlight"


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def defaults() -> dict:
    values = load("defaults/main.yml")
    values["bot_service_user"] = "mascotte"
    values["bot_service_exec_start"] = EXEC_START
    return values


def render_text(**overrides) -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False, trim_blocks=True)  # noqa: S701 - renders a systemd unit, not HTML
    template = env.from_string((ROLE / "templates" / "moonlight-bot.service.j2").read_text())
    return template.render({**defaults(), **overrides})


def render(**overrides) -> configparser.ConfigParser:
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string(render_text(**overrides))
    return unit


def task(name: str) -> dict:
    return next(t for t in load("tasks/main.yml") if t["name"] == name)


def test_unit_is_a_notify_service_with_watchdog_and_exec_start_from_variables():
    service = render(bot_service_exec_start="/opt/bot run", bot_service_watchdog_sec=7)["Service"]
    assert service["Type"] == "notify"
    assert service["NotifyAccess"] == "main"
    assert service["ExecStart"] == "/opt/bot run"
    assert service["WatchdogSec"] == "7"


def test_unit_runs_from_the_working_directory_when_it_is_set():
    text = render_text(bot_service_working_directory="/home/mascotte/Moonlight")
    assert "\nWorkingDirectory=/home/mascotte/Moonlight\n" in text
    service = render(bot_service_working_directory="/home/mascotte/Moonlight")["Service"]
    assert service["WorkingDirectory"] == "/home/mascotte/Moonlight"


def test_unit_has_no_working_directory_line_when_it_is_empty():
    assert defaults()["bot_service_working_directory"] == ""
    text = render_text()
    assert "WorkingDirectory" not in text
    assert "\n\n\n" not in text


def test_unit_restarts_on_failure_within_a_start_limit():
    unit = render(bot_service_start_limit_burst=3, bot_service_start_limit_interval_sec=60)
    assert unit["Service"]["Restart"] == "on-failure"
    assert unit["Unit"]["StartLimitBurst"] == "3"
    assert unit["Unit"]["StartLimitIntervalSec"] == "60"


def test_every_stop_runs_the_release_script_on_the_leonardo_symlink():
    service = render()["Service"]
    assert (
        service["ExecStopPost"]
        == "/usr/local/libexec/moonlight-release-inputs /dev/moonlight-arduino"
    )
    assert "ExecStop" not in service


def test_unit_cannot_be_enabled_so_nothing_starts_the_bot():
    unit = render()
    assert "Install" not in unit.sections()
    assert "WantedBy" not in render_text()


def test_nothing_in_the_role_or_unit_turns_live_on():
    tasks = ROLE / "tasks" / "main.yml"
    for path in ROLE.rglob("*"):
        if path.is_file() and path != tasks and "__pycache__" not in path.parts:
            assert "live" not in path.read_text().lower(), path
    guard = task("Refuse a missing ExecStart or one that sets live mode")
    others = [t for t in load("tasks/main.yml") if t != guard]
    assert "live" not in yaml.safe_dump(others).lower()
    assert "live" not in render_text().lower()


def test_role_never_starts_or_enables_a_service():
    for entry in load("tasks/main.yml") + load("handlers/main.yml"):
        assert "ansible.builtin.systemd_service" not in entry
        assert "ansible.builtin.service" not in entry
        argv = entry.get("ansible.builtin.command", {}).get("argv", [])
        assert "start" not in argv
        assert "enable" not in argv


def test_exec_start_is_required_and_may_not_mention_live():
    guard = task("Refuse a missing ExecStart or one that sets live mode")["ansible.builtin.assert"]
    assert "bot_service_exec_start | length > 0" in guard["that"]
    assert "'live' not in bot_service_exec_start | lower" in guard["that"]
    assert load("defaults/main.yml")["bot_service_exec_start"] == ""


def test_unit_and_script_are_root_owned_so_the_bot_cannot_edit_them():
    unit = task("Install the bot user unit")["ansible.builtin.template"]
    script = task("Install the release-all script")["ansible.builtin.copy"]
    assert unit["dest"] == "{{ bot_service_unit_dir }}/{{ bot_service_name }}.service"
    assert load("defaults/main.yml")["bot_service_unit_dir"] == "/etc/systemd/user"
    assert (unit["owner"], unit["mode"]) == ("root", "0644")
    assert (script["owner"], script["mode"]) == ("root", "0755")
    assert script["src"] == "moonlight-release-inputs.py"


def test_unit_change_reloads_only_a_running_user_manager():
    assert task("Install the bot user unit")["notify"] == "Reload the bot user's systemd manager"
    handler = load("handlers/main.yml")[0]
    assert handler["ansible.builtin.command"]["argv"] == [
        "runuser",
        "--user={{ bot_service_user }}",
        "--",
        "env",
        "XDG_RUNTIME_DIR={{ bot_service_runtime_dir }}",
        "systemctl",
        "--user",
        "daemon-reload",
    ]
    assert handler["when"] == "bot_service_manager.stat.exists"


def test_playbook_is_not_imported_by_site_yml():
    assert "bot_service" not in (ANSIBLE / "site.yml").read_text()


@pytest.mark.parametrize(
    "command",
    [
        [str(BIN / "ansible-lint"), "--profile", "production", "--strict"],
        [
            str(BIN / "ansible-playbook"),
            "--syntax-check",
            "-i",
            "localhost,",
            "bot_service.yml",
        ],
    ],
    ids=["ansible-lint", "syntax-check"],
)
def test_ansible_tree_passes(command):
    done = subprocess.run(command, cwd=ANSIBLE, capture_output=True, text=True)  # noqa: S603 - fixed argv, no shell
    assert done.returncode == 0, done.stdout + done.stderr
