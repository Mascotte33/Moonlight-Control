import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible.plugins.filter.core import regex_findall
from ansible.plugins.test.core import TestModule as AnsibleTests

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_wol_in_container import judge  # noqa: E402  (check script lives next to the tests)

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "wol"
BIN = Path(sys.executable).parent
FAKE = ANSIBLE / "tests" / "wol_fake_ethtool.py"
REAL_ETHTOOL = """Settings for enp3s0:
\tSupported ports: [ TP MII ]
\tSupports Wake-on: pumbg
\tWake-on: d
\tCurrent message level: 0x00000033 (51)
\tLink detected: yes
"""


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def env() -> jinja2.Environment:
    e = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)  # noqa: S701 - renders YAML values and a unit file, not HTML
    e.filters["regex_findall"] = regex_findall
    e.tests.update(AnsibleTests().tests())
    return e


def tasks(relative: str) -> dict:
    return {t["name"]: t for t in load(relative)}


def parsed(stdout: str) -> dict:
    facts = tasks("tasks/enable.yml")["Parse the Wake-on-LAN modes"]["ansible.builtin.set_fact"]
    return {k: env().from_string(v).render(wol_status={"stdout": stdout}) for k, v in facts.items()}


def detected(facts: dict) -> str:
    expr = load("vars/main.yml")["wol_detected_nic"]
    return env().from_string(expr).render(ansible_facts=facts).strip()


def test_role_regexes_carry_no_backslashes():
    facts = tasks("tasks/enable.yml")["Parse the Wake-on-LAN modes"]["ansible.builtin.set_fact"]
    assert not any("\\" in value for value in facts.values())


def test_site_runs_the_wol_playbook():
    site = yaml.safe_load((ANSIBLE / "site.yml").read_text())
    assert {
        "name": "Wake-on-LAN on Moonlight laptops",
        "ansible.builtin.import_playbook": "wol.yml",
    } in site
    play = yaml.safe_load((ANSIBLE / "wol.yml").read_text())[0]
    assert play["roles"] == [{"role": "wol"}]
    assert play["become"] is True


def test_ethtool_output_parses_supported_and_current_modes():
    assert parsed(REAL_ETHTOOL) == {"wol_supports": "pumbg", "wol_current": "d"}


def test_ethtool_modes_parse_with_spaces_instead_of_tabs():
    text = "Settings for eth0:\n  Supports Wake-on:   g\n  Wake-on:   g\n"
    assert parsed(text) == {"wol_supports": "g", "wol_current": "g"}


def test_ethtool_output_without_wake_on_lines_parses_empty():
    assert parsed("Settings for eth0:\n\tLink detected: yes\n") == {
        "wol_supports": "",
        "wol_current": "",
    }


def test_magic_packet_is_set_only_when_supported_and_not_already_on():
    block = tasks("tasks/enable.yml")["Set Wake-on-LAN magic packet and keep it across reboots"]
    assert block["when"] == "'g' in wol_supports"
    inner = {t["name"]: t for t in block["block"]}
    now = inner["Set Wake-on-LAN magic packet now"]
    assert now["ansible.builtin.command"] == "{{ wol_ethtool }} -s {{ wol_nic }} wol g"
    assert now["when"] == "wol_current != 'g'"
    assert inner["Enable the Wake-on-LAN unit for the NIC"]["ansible.builtin.systemd_service"] == {
        "name": "mlc-wol@{{ wol_nic }}.service",
        "enabled": True,
        "daemon_reload": True,
    }


def test_unsupported_nic_is_reported_not_failed():
    report = tasks("tasks/enable.yml")["Report that the NIC cannot wake on a magic packet"]
    assert report["when"] == "'g' not in wol_supports"
    assert "does not support" in report["ansible.builtin.debug"]["msg"]


def test_unit_reapplies_wol_g_at_every_boot():
    unit = env().from_string((ROLE / "templates" / "mlc-wol@.service.j2").read_text())
    lines = unit.render(wol_ethtool="/usr/sbin/ethtool").splitlines()
    assert "Type=oneshot" in lines
    assert "ExecStart=/usr/sbin/ethtool -s %i wol g" in lines
    assert "WantedBy=multi-user.target" in lines
    assert "After=network-online.target NetworkManager.service" in lines


def test_detection_picks_the_wired_nic_with_a_driver():
    facts = {
        "interfaces": ["lo", "wlp2s0", "enp3s0", "tailscale0", "docker0"],
        "lo": {"type": "loopback"},
        "wlp2s0": {"type": "ether", "module": "iwlwifi"},
        "enp3s0": {"type": "ether", "module": "r8169"},
        "tailscale0": {"type": "unknown"},
        "docker0": {"type": "bridge"},
    }
    assert detected(facts) == "enp3s0"


def test_detection_finds_nothing_on_wifi_only_or_virtual_nics():
    facts = {
        "interfaces": ["wlp2s0", "veth1-a", "eth0"],
        "wlp2s0": {"type": "ether", "module": "iwlwifi"},
        "veth1_a": {"type": "ether"},
        "eth0": {"type": "ether"},
    }
    assert detected(facts) == ""


def test_explicit_interface_wins_over_detection():
    assert load("vars/main.yml")["wol_nic"] == (
        "{{ wol_interface if wol_interface | length > 0 else wol_detected_nic }}"
    )
    assert load("defaults/main.yml")["wol_interface"] == ""


def test_fake_ethtool_refuses_a_mode_the_nic_lacks(tmp_path, monkeypatch):
    sys.path.insert(0, str(FAKE.parent))
    import wol_fake_ethtool

    monkeypatch.setattr(wol_fake_ethtool, "STATE", tmp_path)
    (tmp_path / "eth9.supports").write_text("pumb")
    assert wol_fake_ethtool.main(["-s", "eth9", "wol", "g"]) == 75
    assert not (tmp_path / "eth9").exists()
    assert wol_fake_ethtool.main(["-s", "eth0", "wol", "g"]) == 0
    assert (tmp_path / "eth0").read_text() == "g"


def passing_seen() -> dict:
    ok = {"rc": 0, "failed": 0, "changed": 0, "output": ""}
    return {
        "detect_run": {**ok, "output": "no wired NIC found"},
        "veth_run": {**ok, "output": "eth0 does not support"},
        "unit_after_skips": False,
        "first_run": {**ok, "changed": 3},
        "second_run": ok,
        "mode_after_run": "g",
        "unit_enabled": "enabled",
        "unit": "ExecStart=/srv/ansible/tests/wol_fake_ethtool.py -s %i wol g",
        "mode_after_reboot": "g",
        "no_g_run": {**ok, "output": "eth9 does not support"},
        "no_g_mode": "",
        "no_g_unit_enabled": "disabled",
    }


def test_judge_passes_a_good_run():
    assert all(judge(passing_seen()).values())


@pytest.mark.parametrize(
    ("key", "value", "check"),
    [
        ("mode_after_reboot", "d", "wol g restored after reboot"),
        (
            "second_run",
            {"rc": 0, "failed": 0, "changed": 1, "output": ""},
            "second run changes nothing",
        ),
        ("no_g_mode", "g", "NIC without g: nothing set, no unit enabled"),
        (
            "veth_run",
            {"rc": 2, "failed": 1, "changed": 0, "output": ""},
            "veth without WoL: run passes and reports the skip",
        ),
        ("unit_after_skips", True, "skipped runs install no unit"),
    ],
)
def test_judge_fails_each_broken_outcome(key, value, check):
    seen = passing_seen()
    seen[key] = value
    assert judge(seen)[check] is False


@pytest.mark.parametrize(
    "command",
    [
        [str(BIN / "ansible-lint"), "--profile", "production", "--strict"],
        [str(BIN / "ansible-playbook"), "--syntax-check", "-i", "localhost,", "wol.yml"],
        [str(BIN / "ansible-playbook"), "--syntax-check", "-i", "localhost,", "site.yml"],
    ],
    ids=["ansible-lint", "syntax-check-wol", "syntax-check-site"],
)
def test_ansible_tree_passes(command):
    done = subprocess.run(command, cwd=ANSIBLE, capture_output=True, text=True)  # noqa: S603 - fixed argv, no shell
    assert done.returncode == 0, done.stdout + done.stderr
