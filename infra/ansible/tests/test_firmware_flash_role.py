import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_firmware_flash_in_container import (  # noqa: E402  (check script lives next to the tests)
    INSTALLED,
    NOT_VERIFIED,
    REFUSED_HEX,
    USER,
    judge,
)

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "firmware_flash"
BIN = Path(sys.executable).parent
CHANGING = {"ansible.builtin.file", "ansible.builtin.copy", "ansible.builtin.command"}


def tasks() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())


def module(task: dict) -> str:
    return next(k for k in task if k.startswith("ansible.builtin."))


def by_name(name: str) -> dict:
    return next(t for t in tasks() if t["name"] == name)


def play() -> dict:
    plays = yaml.safe_load((ANSIBLE / "firmware_flash.yml").read_text())
    assert len(plays) == 1
    return plays[0]


def test_playbook_targets_laptops_unless_target_is_given():
    assert play()["hosts"] == "{{ target | default('laptops') }}"


def test_playbook_flashes_one_machine_at_a_time_and_stops_on_the_first_failure():
    assert play()["serial"] == 1
    assert play()["max_fail_percentage"] == 0
    assert play()["become"] is True
    assert play()["roles"] == [{"role": "firmware_flash"}]


def test_site_does_not_flash_firmware():
    assert "firmware_flash.yml" not in (ANSIBLE / "site.yml").read_text()


def test_hex_is_checked_on_the_pc_before_any_change():
    names = [t["name"] for t in tasks()]
    first_change = next(i for i, t in enumerate(tasks()) if module(t) in CHANGING)
    for check in (
        "Refuse a run without a firmware hex",
        "Read the firmware hex on the PC",
        "Refuse a firmware hex that is missing or not a file",
    ):
        assert names.index(check) < first_change
    read = by_name("Read the firmware hex on the PC")
    assert read["delegate_to"] == "localhost"
    assert read["become"] is False
    refuse = by_name("Refuse a firmware hex that is missing or not a file")[
        "ansible.builtin.assert"
    ]
    assert refuse["that"] == [
        "firmware_flash_hex_stat.stat.exists",
        "firmware_flash_hex_stat.stat.isreg",
    ]


def test_the_flash_runs_the_script_as_the_bot_user_on_the_copied_hex():
    argv = by_name("Flash as the bot user")["ansible.builtin.command"]["argv"]
    assert argv[:3] == ["runuser", "--user={{ firmware_flash_user }}", "--"]
    assert argv[argv.index("--hex") + 1] == "{{ firmware_flash_dir }}/moonlight.hex"
    copy = by_name("Copy the firmware hex")["ansible.builtin.copy"]
    assert copy["dest"] == "{{ firmware_flash_dir }}/moonlight.hex"
    assert copy["src"] == "{{ firmware_flash_hex_stat.stat.path }}"
    script = by_name("Install the flash script")["ansible.builtin.copy"]
    assert script["src"] == "moonlight-firmware-flash.py"
    assert "{{ firmware_flash_script }}" in argv


def test_a_non_zero_exit_fails_the_play_with_the_script_stderr():
    flash = by_name("Flash as the bot user")
    assert flash["failed_when"] is False
    fail = by_name("Fail the play when the firmware is not verified")
    assert fail["when"] == "firmware_flash_result.rc != 0"
    assert "{{ firmware_flash_result.stderr | trim }}" in fail["ansible.builtin.fail"]["msg"]
    names = [t["name"] for t in tasks()]
    assert names.index(fail["name"]) == names.index(flash["name"]) + 1


def test_the_role_itself_never_starts_or_restarts_the_bot():
    for task in tasks():
        if module(task) != "ansible.builtin.command":
            continue
        argv = task["ansible.builtin.command"]["argv"]
        assert not {"start", "restart", "systemctl"} & set(argv)
    assert all(module(t) != "ansible.builtin.systemd_service" for t in tasks())
    assert all(module(t) != "ansible.builtin.systemd" for t in tasks())


def local_play(tmp_path: Path, **extra: str) -> tuple[subprocess.CompletedProcess, Path]:
    fw = tmp_path / "fw"
    vars_ = {
        "target": "localhost",
        "ansible_become": False,
        "firmware_flash_dir": str(fw),
        "firmware_flash_script": str(tmp_path / "bin" / "flash.py"),
        **extra,
    }
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            json.dumps(vars_),
            "firmware_flash.yml",
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return done, fw


@pytest.mark.parametrize("hex_path", ["", "missing.hex", "a_dir"], ids=["unset", "missing", "dir"])
def test_a_bad_firmware_hex_fails_before_any_change_on_the_host(tmp_path, hex_path):
    (tmp_path / "a_dir").mkdir()
    extra = {"firmware_hex": str(tmp_path / hex_path)} if hex_path else {}
    done, fw = local_play(tmp_path, **extra)
    assert done.returncode != 0
    expected = REFUSED_HEX if hex_path else "pass -e firmware_hex"
    assert expected in done.stdout
    assert not fw.exists()
    assert not (tmp_path / "bin").exists()


def test_syntax_check_passes():
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BIN / "ansible-playbook"), "--syntax-check", "-i", "localhost,", "firmware_flash.yml"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def untouched(rc: int = 2, output: str = "") -> dict:
    return {
        "rc": rc,
        "failed": 1,
        "output": output,
        "calls": [],
        "serial": [],
        "installed": False,
        "script": False,
    }


def good_seen() -> dict:
    avrdude = f"{USER} avrdude -p atmega32u4 -c avr109 -P x -U flash:w:{INSTALLED}:i"
    stop = [
        f"{USER} systemctl --user is-active m",
        f"{USER} systemctl --user stop moonlight-bot",
        f"{USER} systemctl --user is-active m",
    ]
    return {
        "no_hex": untouched(output="pass -e firmware_hex=<path>"),
        "missing_hex": untouched(output=REFUSED_HEX),
        "hex_is_a_dir": untouched(output=REFUSED_HEX),
        "ok": {
            "rc": 0,
            "failed": 0,
            "output": "",
            "calls": [*stop, avrdude, f"{USER} systemctl --user start moonlight-bot"],
            "serial": ["X -> OK", "P -> PONG"],
            "installed": True,
            "script": True,
        },
        "avrdude_fails": {
            "rc": 2,
            "failed": 1,
            "output": f"exited 6: avrdude exited 1; {NOT_VERIFIED}",
            "calls": [*stop, avrdude],
            "serial": ["X -> OK"],
            "installed": True,
            "script": True,
        },
    }


def test_judge_passes_a_good_run():
    assert all(judge(good_seen()).values())


def test_judge_fails_when_a_bad_hex_installed_anything():
    seen = good_seen()
    seen["missing_hex"]["installed"] = True
    assert not judge(seen)["a missing hex fails before any change"]


def test_judge_fails_when_a_failed_flash_starts_the_bot():
    seen = good_seen()
    seen["avrdude_fails"]["calls"].append(f"{USER} systemctl --user start moonlight-bot")
    assert not judge(seen)["a failed flash never starts the bot"]


def test_judge_fails_when_the_script_runs_as_root():
    seen = good_seen()
    seen["ok"]["calls"] = [c.replace(USER, "root", 1) for c in seen["ok"]["calls"]]
    assert not judge(seen)["the script runs as the bot user"]


def test_judge_fails_when_not_verified_is_hidden():
    seen = good_seen()
    seen["avrdude_fails"]["output"] = "exited 6"
    assert not judge(seen)["a failed avrdude fails the play and shows firmware NOT verified"]


def test_a_missing_bot_user_fails_before_any_change_on_the_host(tmp_path):
    hex_file = tmp_path / "moonlight.hex"
    hex_file.write_text(":00000001FF\n")
    done, fw = local_play(
        tmp_path, firmware_hex=str(hex_file), firmware_flash_user="mlc-no-such-user"
    )
    assert done.returncode != 0
    before_fatal = done.stdout.split("fatal:")[0]
    assert before_fatal.rsplit("TASK [", 1)[1].startswith("firmware_flash : Look up the bot user")
    assert not fw.exists()
    assert not (tmp_path / "bin").exists()
