import json
import subprocess
import sys
from pathlib import Path

import pytest

ANSIBLE = Path(__file__).resolve().parents[1]
PLAYBOOK = ANSIBLE / "firmware_flash.yml"
BIN = Path(sys.executable).parent
REFUSED_HEX = "is missing or not a file; nothing changed"
NO_HEX = "pass -e firmware_hex"
LOOKUP = "firmware_flash : Look up the bot user"


def playbook(cwd: Path, inventory: str, extra: dict, *more: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            inventory,
            "-e",
            json.dumps(extra),
            *more,
            str(PLAYBOOK),
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=100,
        env={"ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"), "PATH": f"{BIN}:/usr/bin:/bin"},
    )


def single(tmp_path: Path, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
    vars_ = {
        "target": "localhost",
        "ansible_become": False,
        "ansible_connection": "local",
        "firmware_flash_dir": str(tmp_path / "fw"),
        "firmware_flash_script": str(tmp_path / "bin" / "flash.py"),
        "firmware_flash_user": "mlc-no-such-user",
        **extra,
    }
    return playbook(cwd or ANSIBLE, "localhost,", vars_)


def failed_task(done: subprocess.CompletedProcess) -> str:
    return done.stdout.split("fatal:")[0].rsplit("TASK [", 1)[1]


def untouched(tmp_path: Path) -> bool:
    return not (tmp_path / "fw").exists() and not (tmp_path / "bin").exists()


@pytest.mark.parametrize("value", [" ", "\t\n"], ids=["space", "blank"])
def test_a_blank_firmware_hex_is_treated_as_unset(tmp_path, value):
    done = single(tmp_path, firmware_hex=value)
    assert done.returncode != 0
    assert NO_HEX in done.stdout
    assert untouched(tmp_path)


def test_a_symlink_to_a_directory_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link.hex").symlink_to(tmp_path / "real")
    done = single(tmp_path, firmware_hex=str(tmp_path / "link.hex"))
    assert done.returncode != 0
    assert REFUSED_HEX in done.stdout
    assert untouched(tmp_path)


def test_a_dangling_symlink_is_refused(tmp_path):
    (tmp_path / "gone.hex").symlink_to(tmp_path / "nowhere.hex")
    done = single(tmp_path, firmware_hex=str(tmp_path / "gone.hex"))
    assert done.returncode != 0
    assert REFUSED_HEX in done.stdout
    assert untouched(tmp_path)


def test_a_symlink_to_a_file_passes_the_hex_check(tmp_path):
    (tmp_path / "real.hex").write_text(":00000001FF\n")
    (tmp_path / "link.hex").symlink_to(tmp_path / "real.hex")
    done = single(tmp_path, firmware_hex=str(tmp_path / "link.hex"))
    assert done.returncode != 0
    assert failed_task(done).startswith(LOOKUP)
    assert untouched(tmp_path)


def test_a_relative_hex_path_resolves_from_the_operator_cwd(tmp_path):
    work = tmp_path / "work dir"
    work.mkdir()
    (work / "build").mkdir()
    (work / "build" / "moon light.hex").write_text(":00000001FF\n")
    done = single(tmp_path, cwd=work, firmware_hex="build/moon light.hex")
    assert done.returncode != 0
    assert failed_task(done).startswith(LOOKUP)
    assert untouched(tmp_path)


def fleet(tmp_path: Path, hosts: dict[str, dict]) -> Path:
    inventory = {
        "laptops": {
            "hosts": {
                name: {
                    "ansible_connection": "local",
                    "ansible_python_interpreter": sys.executable,
                    "firmware_flash_dir": str(tmp_path / name / "fw"),
                    "firmware_flash_script": str(tmp_path / name / "bin" / "flash.py"),
                    **vars_,
                }
                for name, vars_ in hosts.items()
            }
        }
    }
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(inventory))
    return path


def test_default_target_is_the_laptops_group_and_lists_every_laptop(tmp_path):
    inventory = fleet(tmp_path, {"m1": {}, "m2": {}, "m3": {}})
    done = playbook(ANSIBLE, str(inventory), {}, "--list-hosts")
    assert done.returncode == 0, done.stdout + done.stderr
    listed = [line.strip() for line in done.stdout.splitlines() if line.startswith("      ")]
    assert sorted(listed) == ["m1", "m2", "m3"]


def test_a_failure_on_the_first_machine_leaves_every_later_machine_untouched(tmp_path):
    hex_file = tmp_path / "moonlight.hex"
    hex_file.write_text(":00000001FF\n")
    inventory = fleet(
        tmp_path,
        {
            "m1": {"firmware_flash_user": "mlc-no-such-user"},
            "m2": {"firmware_flash_user": "root"},
            "m3": {"firmware_flash_user": "root"},
        },
    )
    done = playbook(
        ANSIBLE, str(inventory), {"firmware_hex": str(hex_file), "ansible_become": False}
    )
    assert done.returncode != 0
    assert "fatal: [m1]" in done.stdout
    assert "[m2]" not in done.stdout
    assert "[m3]" not in done.stdout
    for name in ("m1", "m2", "m3"):
        assert not (tmp_path / name).exists()
