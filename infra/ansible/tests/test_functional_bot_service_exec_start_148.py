import configparser
import os
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "bot_service"
BIN = Path(sys.executable).parent


def refuse_task() -> dict:
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    task = tasks[0]
    assert "ansible.builtin.assert" in task, task
    return task


def run_play(tmp_path: Path, extra: list[str] | None = None) -> subprocess.CompletedProcess:
    (tmp_path / "inventory.ini").write_text("[laptops]\nworker ansible_connection=local\n")
    (tmp_path / "group_vars").symlink_to(ANSIBLE / "group_vars")
    unit = tmp_path / "moonlight-bot.service"
    role = tmp_path / "roles" / "bot_service"
    (role / "tasks").mkdir(parents=True)
    (role / "defaults").symlink_to(ROLE / "defaults")
    (role / "templates").symlink_to(ROLE / "templates")
    render = {
        "name": "Render the unit",
        "ansible.builtin.template": {
            "src": "moonlight-bot.service.j2",
            "dest": str(unit),
            "mode": "0644",
        },
    }
    (role / "tasks" / "main.yml").write_text(yaml.safe_dump([refuse_task(), render]))
    play = [{"hosts": "laptops", "gather_facts": False, "roles": ["bot_service"]}]
    (tmp_path / "play.yml").write_text(yaml.safe_dump(play))
    env = {
        **os.environ,
        "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
        "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
        "ANSIBLE_HOME": str(tmp_path / "home"),
        "ANSIBLE_ROLES_PATH": str(tmp_path / "roles"),
    }
    return subprocess.run(  # noqa: S603 - fixed ansible-playbook argv built by the test
        [
            str(BIN / "ansible-playbook"),
            "-i",
            str(tmp_path / "inventory.ini"),
            str(tmp_path / "play.yml"),
            *(extra or []),
        ],
        cwd=ANSIBLE,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def rendered_exec_start(tmp_path: Path) -> list[str]:
    result = run_play(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    text = (tmp_path / "moonlight-bot.service").read_text()
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string(text)
    lines = [line for line in text.splitlines() if line.startswith("ExecStart=")]
    assert len(lines) == 1, text
    return shlex.split(unit["Service"]["ExecStart"])


def test_ansible_renders_the_worker_exec_start_on_one_line_for_the_autologin_user(tmp_path):
    argv = rendered_exec_start(tmp_path)
    assert argv[:3] == ["/home/mascotte/Moonlight/.venv/bin/python", "-m", "moonlight.gui"]
    assert "{{" not in " ".join(argv)
    assert argv[argv.index("--pc-silent-after") + 1] == "10"
    assert argv[argv.index("--hp-critical-below") + 1] == "30"
    assert "--control" in argv and "--minimized" in argv
    assert "--start" not in argv


def test_role_refusal_check_accepts_the_worker_value_and_still_refuses_live(tmp_path):
    rendered_exec_start(tmp_path)
    live = tmp_path / "live"
    live.mkdir()
    refused = run_play(live, ["-e", "bot_service_exec_start='/opt/bot --live'"])
    assert refused.returncode != 0
    assert "must not mention live mode" in refused.stdout + refused.stderr
    assert not (live / "moonlight-bot.service").exists()


def test_unit_with_the_worker_value_still_releases_inputs_on_every_stop(tmp_path):
    run_play(tmp_path)
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string((tmp_path / "moonlight-bot.service").read_text())
    service = unit["Service"]
    assert (
        service["ExecStopPost"]
        == "/usr/local/libexec/moonlight-release-inputs /dev/moonlight-arduino"
    )
    assert service["Type"] == "notify"
    assert service["Restart"] == "on-failure"
