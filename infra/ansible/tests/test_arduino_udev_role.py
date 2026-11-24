import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "arduino_udev"
BIN = Path(sys.executable).parent


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def render(**overrides) -> list[str]:
    env = jinja2.Environment(trim_blocks=True, undefined=jinja2.StrictUndefined, autoescape=False)  # noqa: S701 - renders a udev rule, not HTML
    template = env.from_string((ROLE / "templates" / "moonlight-arduino.rules.j2").read_text())
    return template.render({**load("defaults/main.yml"), **overrides}).splitlines()


def task(name: str) -> dict:
    return next(t for t in load("tasks/main.yml") if t["name"] == name)


def test_rule_links_the_leonardo_to_the_path_the_bot_opens():
    lines = render()
    expected = (
        'SUBSYSTEM=="tty", ATTRS{idVendor}=="2341", ATTRS{idProduct}=="8036", '
        'SYMLINK+="moonlight-arduino", GROUP="dialout", MODE="0660"'
    )
    assert expected in lines


def test_rule_hides_every_arduino_vendor_from_modemmanager():
    lines = render()
    for vendor in ("2341", "2a03"):
        assert (
            f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="{vendor}", ENV{{ID_MM_DEVICE_IGNORE}}="1"'
            in lines
        )


def test_rule_skips_remove_events_and_ends_at_its_label():
    lines = render()
    assert lines[0] == 'ACTION=="remove", GOTO="moonlight_arduino_end"'
    assert lines[-1] == 'LABEL="moonlight_arduino_end"'


def test_rule_renders_only_configured_devices():
    lines = render(
        arduino_udev_leonardo_ids=[{"vendor": "1b4f", "product": "9206"}],
        arduino_udev_modemmanager_ignore_vendors=["1b4f"],
        arduino_udev_symlink="moonlight-test",
    )
    assert len(lines) == 4
    assert 'ATTRS{idProduct}=="9206", SYMLINK+="moonlight-test"' in lines[2]
    assert not any("2341" in line for line in lines)


def test_rule_file_is_numbered_before_modemmanager_rules():
    path = Path(load("defaults/main.yml")["arduino_udev_rules_path"])
    assert path.parent == Path("/etc/udev/rules.d")
    assert int(path.name.split("-")[0]) < 77


def test_rule_install_is_validated_by_udevadm_and_reloads_udev():
    install = task("Install the Moonlight Arduino udev rule")["ansible.builtin.template"]
    assert install["validate"].startswith("udevadm verify ")
    assert install["validate"].endswith(" %s")
    assert install["mode"] == "0644"
    assert task("Install the Moonlight Arduino udev rule")["notify"] == "Reload udev rules"
    handlers = {h["name"]: h for h in load("handlers/main.yml")}
    assert handlers["Reload udev rules"]["notify"] == "Retrigger USB serial devices"
    assert (
        "udevadm control --reload-rules" in handlers["Reload udev rules"]["ansible.builtin.command"]
    )


def test_modemmanager_is_stopped_disabled_and_masked_when_installed():
    stop = task("Stop, disable and mask ModemManager")
    assert stop["ansible.builtin.systemd_service"] == {
        "name": "ModemManager.service",
        "state": "stopped",
        "enabled": False,
        "masked": True,
    }
    assert "arduino_udev_modemmanager_installed | bool" in stop["when"]


def test_modemmanager_is_masked_even_when_absent():
    mask = task("Mask ModemManager so a later install cannot start it")
    assert mask["ansible.builtin.systemd_service"] == {
        "name": "ModemManager.service",
        "masked": True,
    }
    assert "not arduino_udev_modemmanager_installed | bool" in mask["when"]


def test_modemmanager_is_turned_off_by_default():
    assert load("defaults/main.yml")["arduino_udev_modemmanager_off"] is True


@pytest.mark.parametrize(
    "command",
    [
        [str(BIN / "ansible-lint"), "--profile", "production", "--strict"],
        [
            str(BIN / "ansible-playbook"),
            "--syntax-check",
            "-i",
            "localhost,",
            "arduino_udev.yml",
        ],
    ],
    ids=["ansible-lint", "syntax-check"],
)
def test_ansible_tree_passes(command):
    done = subprocess.run(command, cwd=ANSIBLE, capture_output=True, text=True)  # noqa: S603 - fixed argv, no shell
    assert done.returncode == 0, done.stdout + done.stderr
