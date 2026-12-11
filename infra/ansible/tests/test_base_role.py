import configparser
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "base"
BIN = Path(sys.executable).parent
FEATURE_MAP = ANSIBLE.parents[1] / "verify" / "features" / "infra-base.md"


def ini(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(path)
    return parser


def defaults() -> dict:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def role_tasks() -> list[dict]:
    tasks = []
    for folder in ("tasks", "handlers"):
        for path in sorted((ROLE / folder).glob("*.yml")):
            tasks.extend(yaml.safe_load(path.read_text()) or [])
    return tasks


def test_ansible_lint_passes_at_production_profile():
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BIN / "ansible-lint")], cwd=ANSIBLE, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "'production'" in result.stdout + result.stderr


@pytest.mark.parametrize("playbook", ["site.yml", "base.yml", "tests/base-verify.yml"])
def test_playbook_passes_syntax_check(playbook):
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "tests/base-inventory.yml",
            "--syntax-check",
            playbook,
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def site_imports() -> list[str]:
    plays = yaml.safe_load((ANSIBLE / "site.yml").read_text())
    return [play["ansible.builtin.import_playbook"] for play in plays]


def test_site_prepares_the_laptop_before_joining_the_tailnet():
    assert site_imports() == [
        "base.yml",
        "arduino_udev.yml",
        "tailscale.yml",
        "github_runner.yml",
        "wol.yml",
    ]


def test_feature_map_states_the_site_order_that_site_yml_runs():
    sentence = re.search(r"`site\.yml` runs (.+?)\.\s", FEATURE_MAP.read_text(), re.DOTALL)
    assert re.findall(r"`([a-z_]+\.yml)`", sentence.group(1)) == site_imports()


def test_base_playbook_applies_base_role_to_laptops_with_become():
    (play,) = yaml.safe_load((ANSIBLE / "base.yml").read_text())
    assert play["hosts"] == "laptops"
    assert play["become"] is True
    assert {"role": "base"} in play["roles"]


def test_every_dconf_key_is_locked_and_every_lock_has_a_value():
    keyfile = ini(ROLE / "files" / "dconf-no-blanking")
    keys = {f"/{section}/{key}" for section in keyfile.sections() for key in keyfile[section]}
    locks = set((ROLE / "files" / "dconf-no-blanking-locks").read_text().split())
    assert keys == locks


def test_dconf_profile_puts_system_db_under_user_db():
    lines = (ROLE / "files" / "dconf-profile-user").read_text().split()
    assert lines == ["user-db:user", "system-db:local"]


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("org/cinnamon/desktop/session", "idle-delay", "uint32 0"),
        ("org/cinnamon/desktop/screensaver", "idle-activation-enabled", "false"),
        ("org/cinnamon/desktop/screensaver", "lock-enabled", "false"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-display-ac", "0"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-display-battery", "0"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-inactive-ac-timeout", "0"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-inactive-battery-timeout", "0"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-inactive-ac-type", "'nothing'"),
        ("org/cinnamon/settings-daemon/plugins/power", "sleep-inactive-battery-type", "'nothing'"),
        ("org/cinnamon/settings-daemon/plugins/power", "lid-close-ac-action", "'nothing'"),
        ("org/cinnamon/settings-daemon/plugins/power", "lid-close-battery-action", "'nothing'"),
        ("org/cinnamon/settings-daemon/plugins/power", "lock-on-suspend", "false"),
    ],
)
def test_cinnamon_key_keeps_the_screen_awake_and_unlocked(section, key, value):
    assert ini(ROLE / "files" / "dconf-no-blanking")[section][key] == value


@pytest.mark.parametrize(
    "key",
    ["HandleLidSwitch", "HandleLidSwitchExternalPower", "HandleLidSwitchDocked", "IdleAction"],
)
def test_logind_ignores_lid_and_idle(key):
    assert ini(ROLE / "files" / "logind-lid.conf")["Login"][key] == "ignore"


@pytest.mark.parametrize("option", ["BlankTime", "StandbyTime", "SuspendTime", "OffTime"])
def test_x_server_never_blanks(option):
    assert f'Option "{option}" "0"' in (ROLE / "files" / "xorg-no-blanking.conf").read_text()


def test_every_sleep_target_is_masked():
    assert set(defaults()["base_sleep_targets"]) == {
        "sleep.target",
        "suspend.target",
        "hibernate.target",
        "hybrid-sleep.target",
        "suspend-then-hibernate.target",
    }


def test_default_session_is_cinnamon_on_x11():
    assert defaults()["base_x11_session"] == "cinnamon"


def test_lightdm_dropin_sets_exactly_the_keys_stripped_from_lightdm_conf():
    lines = (ROLE / "templates" / "lightdm-base.conf.j2").read_text().splitlines()
    assert lines[0] == "[Seat:*]"
    template = dict(line.split("=", 1) for line in lines[1:])
    assert list(template) == defaults()["base_lightdm_seat_keys"]
    assert template["autologin-user"] == "{{ base_autologin_user }}"
    assert template["autologin-user-timeout"] == "0"
    assert template["autologin-session"] == "{{ base_x11_session }}"
    assert template["user-session"] == "{{ base_x11_session }}"


def test_lightdm_dropin_sorts_after_other_dropins():
    (task,) = [t for t in role_tasks() if "ansible.builtin.template" in t]
    assert Path(task["ansible.builtin.template"]["dest"]).name.startswith("99-")


def test_role_never_restarts_or_stops_a_running_service():
    for task in role_tasks():
        for module in ("ansible.builtin.systemd_service", "ansible.builtin.service"):
            state = (task.get(module) or {}).get("state")
            assert state in (None, "reloaded"), task["name"]


def test_role_only_reloads_logind():
    reloaded = [
        t["ansible.builtin.systemd_service"]["name"]
        for t in role_tasks()
        if (t.get("ansible.builtin.systemd_service") or {}).get("state") == "reloaded"
    ]
    assert reloaded == ["systemd-logind"]


def mss_linux_libraries() -> set[str]:
    folder = Path(importlib.util.find_spec("mss").origin).parent / "linux"
    names = set()
    for path in folder.glob("*.py"):
        names.update(re.findall(r'find_library\("([^"]+)"\)', path.read_text()))
    return names


def test_capture_libraries_cover_every_library_mss_looks_up():
    assert set(defaults()["base_x11_capture_libraries"]) == mss_linux_libraries()


def test_capture_libraries_name_the_packages_that_ship_them():
    assert defaults()["base_x11_capture_libraries"] == {
        "X11": "libx11-6",
        "Xfixes": "libxfixes3",
        "Xrandr": "libxrandr2",
        "xcb": "libxcb1",
        "xcb-randr": "libxcb-randr0",
        "xcb-render": "libxcb-render0",
        "xcb-shm": "libxcb-shm0",
        "xcb-xfixes": "libxcb-xfixes0",
    }


def test_role_installs_the_capture_packages_idempotently():
    (task,) = [t for t in role_tasks() if t["name"].startswith("Install the X11 and XCB")]
    apt = task["ansible.builtin.apt"]
    assert apt["name"] == "{{ base_x11_capture_libraries.values() | list }}"
    assert apt["state"] == "present"


def test_main_imports_the_capture_libraries_tasks():
    imports = [
        t["ansible.builtin.import_tasks"]
        for t in yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    ]
    assert "capture_libs.yml" in imports


def test_verify_resolves_every_capture_library_with_find_library():
    text = (ANSIBLE / "tests" / "base-verify.yml").read_text()
    assert "ctypes.util.find_library" in text
    assert "base_x11_capture_libraries.keys()" in text
