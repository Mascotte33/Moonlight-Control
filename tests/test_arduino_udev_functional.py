import re
import shutil
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
ROLE = ANSIBLE / "roles" / "arduino_udev"
BIN = Path(sys.executable).parent
TOKEN = re.compile(r'([A-Z_]+(?:\{[^}]+\})?)(==|!=|\+=|=)"([^"]*)"')
DEVICE_KEYS = {"ACTION", "SUBSYSTEM"}
MODEMMANAGER_RULES = ("77-mm-usb-device-blacklist.rules", "80-mm-candidate.rules")


def defaults() -> dict:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def rendered(**overrides) -> str:
    env = jinja2.Environment(trim_blocks=True, undefined=jinja2.StrictUndefined, autoescape=False)  # noqa: S701 - renders a udev rule, not HTML
    template = env.from_string((ROLE / "templates" / "moonlight-arduino.rules.j2").read_text())
    return template.render({**defaults(), **overrides})


def tty_event(vendor: str, product: str, action: str = "add") -> dict:
    return {
        "action": action,
        "chain": [
            {"subsystem": "tty", "attrs": {}},
            {"subsystem": "usb", "attrs": {"bInterfaceClass": "02"}},
            {"subsystem": "usb", "attrs": {"idVendor": vendor, "idProduct": product}},
        ],
    }


def usb_device_event(vendor: str, product: str) -> dict:
    return {
        "action": "add",
        "chain": [{"subsystem": "usb", "attrs": {"idVendor": vendor, "idProduct": product}}],
    }


def device_key_matches(key: str, op: str, value: str, event: dict) -> bool:
    actual = event["action"] if key == "ACTION" else event["chain"][0]["subsystem"]
    return (actual == value) == (op == "==")


def ancestor_matches(ancestor: dict, keys: list[tuple[str, str, str]]) -> bool:
    for key, op, value in keys:
        if key == "SUBSYSTEMS":
            actual = ancestor["subsystem"]
        else:
            actual = ancestor["attrs"].get(key[len("ATTRS{") : -1])
        if (actual == value) != (op == "=="):
            return False
    return True


def matches(tests: list[tuple[str, str, str]], event: dict) -> bool:
    own = [t for t in tests if t[0] in DEVICE_KEYS]
    parent = [t for t in tests if t[0] not in DEVICE_KEYS]
    if not all(device_key_matches(*t, event) for t in own):
        return False
    return not parent or any(ancestor_matches(a, parent) for a in event["chain"])


def apply_rules(text: str, event: dict) -> dict:
    result = {"env": {}, "symlinks": [], "group": None, "mode": None}
    goto = None
    for line in filter(None, text.splitlines()):
        tokens = TOKEN.findall(line)
        assert tokens, f"unparsed rule line: {line!r}"
        if goto:
            if ("LABEL", "=", goto) in tokens:
                goto = None
            continue
        tests = [t for t in tokens if t[1] in ("==", "!=")]
        if not matches(tests, event):
            continue
        for key, _, value in (t for t in tokens if t[1] in ("=", "+=")):
            if key == "GOTO":
                goto = value
            elif key.startswith("ENV{"):
                result["env"][key[4:-1]] = value
            elif key == "SYMLINK":
                result["symlinks"].append(value)
            elif key in ("GROUP", "MODE"):
                result[key.lower()] = value
    return result


def play_check(tmp_path: Path, *extra: str) -> dict[str, str]:
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "--check",
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            "target=localhost",
            "-e",
            "ansible_become=false",
            "-e",
            f"ansible_python_interpreter={sys.executable}",
            "-e",
            f"arduino_udev_rules_path={tmp_path / '70-moonlight-arduino.rules'}",
            *extra,
            "arduino_udev.yml",
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    outcomes: dict[str, str] = {}
    task = None
    for line in done.stdout.splitlines():
        header = re.match(r"TASK \[arduino_udev : (.+?)\]", line)
        if header:
            task = header.group(1)
        elif task and re.match(r"(ok|changed|skipping): \[localhost\]", line):
            outcomes[task] = line.split(":")[0]
            task = None
    return outcomes


@pytest.mark.parametrize(
    ("vendor", "product", "linked"),
    [("2341", "8036", True), ("2a03", "8036", True), ("2341", "0036", False)],
    ids=["leonardo-arduino-cc", "leonardo-arduino-org", "leonardo-bootloader"],
)
def test_every_arduino_tty_is_ignored_by_modemmanager_and_only_the_sketch_is_linked(
    vendor, product, linked
):
    result = apply_rules(rendered(), tty_event(vendor, product))
    assert result["env"] == {"ID_MM_DEVICE_IGNORE": "1"}
    assert result["symlinks"] == (["moonlight-arduino"] if linked else [])


def test_leonardo_tty_gets_the_configured_group_and_mode():
    result = apply_rules(rendered(), tty_event("2341", "8036"))
    assert (result["group"], result["mode"]) == ("dialout", "0660")


def test_usb_device_node_itself_carries_the_modemmanager_ignore_flag():
    result = apply_rules(rendered(), usb_device_event("2341", "0036"))
    assert result["env"] == {"ID_MM_DEVICE_IGNORE": "1"}
    assert result["symlinks"] == []


def test_unrelated_usb_serial_device_is_left_alone():
    result = apply_rules(rendered(), tty_event("1b4f", "9206"))
    assert result == {"env": {}, "symlinks": [], "group": None, "mode": None}


def test_remove_event_assigns_nothing():
    result = apply_rules(rendered(), tty_event("2341", "8036", action="remove"))
    assert result == {"env": {}, "symlinks": [], "group": None, "mode": None}


def test_rule_file_sorts_before_every_modemmanager_rule_udev_will_read():
    ours = Path(defaults()["arduino_udev_rules_path"]).name
    installed = [p.name for p in Path("/usr/lib/udev/rules.d").glob("*-mm-*.rules")]
    for theirs in [*MODEMMANAGER_RULES, *installed]:
        assert sorted([ours, theirs])[0] == ours, theirs


def test_rendered_default_rule_passes_udevadm_verify(tmp_path):
    assert shutil.which("udevadm"), "udevadm is required to verify the rule"
    rule = tmp_path / "70-moonlight-arduino.rules"
    rule.write_text(rendered())
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["udevadm", "verify", "--resolve-names=never", str(rule)],  # noqa: S607 - system udevadm
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(
    "overrides",
    [{"arduino_udev_symlink": 'bad"name'}, {"arduino_udev_mode": '06"60'}],
    ids=["quote-in-symlink", "quote-in-mode"],
)
def test_udevadm_verify_rejects_a_malformed_rendering(tmp_path, overrides):
    rule = tmp_path / "70-moonlight-arduino.rules"
    rule.write_text(rendered(**overrides))
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["udevadm", "verify", "--resolve-names=never", str(rule)],  # noqa: S607 - system udevadm
        capture_output=True,
        text=True,
    )
    assert done.returncode != 0


def test_playbook_targets_the_laptops_group_as_root():
    play = yaml.safe_load((ANSIBLE / "arduino_udev.yml").read_text())[0]
    assert play["hosts"] == "{{ target | default('laptops') }}"
    assert play["become"] is True
    assert (ANSIBLE / "group_vars" / "laptops").is_dir()


def test_role_runs_exactly_one_modemmanager_branch_on_this_host(tmp_path):
    outcomes = play_check(tmp_path)
    assert outcomes["Read service states"] == "ok"
    branches = [
        outcomes["Stop, disable and mask ModemManager"],
        outcomes["Mask ModemManager so a later install cannot start it"],
    ]
    assert branches.count("skipping") == 1


def test_switch_off_leaves_modemmanager_untouched(tmp_path):
    outcomes = play_check(tmp_path, "-e", '{"arduino_udev_modemmanager_off": false}')
    assert outcomes["Install the Moonlight Arduino udev rule"] == "changed"
    assert outcomes["Read service states"] == "skipping"
    assert outcomes["Stop, disable and mask ModemManager"] == "skipping"
    assert outcomes["Mask ModemManager so a later install cannot start it"] == "skipping"
