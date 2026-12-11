import configparser
import json
import os
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "agent_service"
BIN = Path(sys.executable).parent
SHA = "2c4ae6285178e48ac6c25a13851c7782fcf621cf"
TOKEN = "a" * 40


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def tasks(file: str) -> list[dict]:
    return load(f"tasks/{file}")


def task(file: str, name: str) -> dict:
    return next(t for t in tasks(file) if t["name"] == name)


def render_text(template: str, **overrides) -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False, trim_blocks=True)  # noqa: S701 - renders a systemd unit, not HTML
    values = {
        **load("defaults/main.yml"),
        "agent_service_current": "/home/mascotte/mlc-releases/current",
        "agent_service_bind_address": "100.100.7.7",
        "agent_service_token": TOKEN,
        **overrides,
    }
    return env.from_string((ROLE / "templates" / template).read_text()).render(values)


def unit() -> configparser.ConfigParser:
    parsed = configparser.ConfigParser(interpolation=None, strict=True)
    parsed.optionxform = str
    parsed.read_string(render_text("mlc-agent.service.j2"))
    return parsed


def run_tasks(tmp_path: Path, file: str, extra_vars: dict, tailscale_ip: str = "100.100.7.7"):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    (fake / "tailscale").write_text(f"#!/bin/sh\nprintf '%s\\n' '{tailscale_ip}'\n")
    (fake / "tailscale").chmod(0o755)
    play = tmp_path / "play.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "agent_service tasks",
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars_files": [str(ROLE / "defaults" / "main.yml")],
                    "tasks": [
                        {"ansible.builtin.import_tasks": str(ROLE / "tasks" / file)},
                        {
                            "ansible.builtin.debug": {
                                "msg": "BIND={{ agent_service_bind_address | default('') }}"
                            }
                        },
                    ],
                }
            ]
        )
    )
    env = {
        **os.environ,
        "PATH": f"{fake}:{BIN}:{os.environ['PATH']}",
        "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
    }
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            json.dumps(extra_vars),
            str(play),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.parametrize(
    ("bind", "tailscale_ip", "expected"),
    [
        ("tailscale", "100.100.7.7", "100.100.7.7"),
        ("tailscale", "100.64.0.1", "100.64.0.1"),
        ("tailscale", "100.127.255.254", "100.127.255.254"),
        ("127.0.0.1", "", "127.0.0.1"),
    ],
)
def test_bind_is_the_tailscale_ip_or_loopback(tmp_path, bind, tailscale_ip, expected):
    done = run_tasks(tmp_path, "bind.yml", {"agent_service_bind": bind}, tailscale_ip)
    assert done.returncode == 0, done.stdout
    assert f'"msg": "BIND={expected}"' in done.stdout


@pytest.mark.parametrize(
    ("bind", "tailscale_ip"),
    [
        ("0.0.0.0", "100.100.7.7"),  # noqa: S104 - the bind the role must refuse
        ("", "100.100.7.7"),
        ("100.100.7.7", "100.100.7.7"),
        ("192.168.1.5", "100.100.7.7"),
        ("tailscale", ""),
        ("tailscale", "0.0.0.0"),  # noqa: S104 - the bind the role must refuse
        ("tailscale", "100.128.0.1"),
        ("tailscale", "10.0.0.5"),
        ("tailscale", "100.100.7.7\n100.100.7.8"),
    ],
)
def test_any_other_bind_is_refused(tmp_path, bind, tailscale_ip):
    done = run_tasks(tmp_path, "bind.yml", {"agent_service_bind": bind}, tailscale_ip)
    assert done.returncode != 0, done.stdout
    assert "BIND=" not in done.stdout


@pytest.mark.parametrize(
    ("extra", "ok"),
    [
        ({"agent_ref": SHA}, True),
        ({"agent_rollback": True}, True),
        ({"agent_rollback": "true"}, True),
        ({}, False),
        ({"agent_ref": "main"}, False),
        ({"agent_ref": SHA[:12]}, False),
        ({"agent_ref": SHA.upper()}, False),
        ({"agent_ref": SHA + "0"}, False),
        ({"agent_ref": "main", "agent_rollback": "false"}, False),
    ],
)
def test_only_a_full_sha_or_a_rollback_is_accepted(tmp_path, extra, ok):
    done = run_tasks(tmp_path, "guards.yml", extra)
    assert (done.returncode == 0) is ok, done.stdout


@pytest.mark.parametrize(
    ("token", "ok"),
    [(TOKEN, True), ("a" * 31, False), ("a" * 20 + " " + "a" * 20, False), ("ä" * 40, False)],
)
def test_token_must_be_one_the_agent_accepts_and_is_never_printed(tmp_path, token, ok):
    done = run_tasks(tmp_path, "token.yml", {"vault_mlc_agent_token": token})
    assert (done.returncode == 0) is ok, done.stdout
    assert token not in done.stdout + done.stderr


def test_missing_token_names_the_vault_key(tmp_path):
    done = run_tasks(tmp_path, "token.yml", {})
    assert done.returncode != 0
    assert "vault_mlc_agent_token" in done.stdout


def test_guards_run_before_anything_changes_the_laptop():
    names = [list(t.values())[1] for t in tasks("main.yml")]
    assert names[:4] == ["guards.yml", "bind.yml", "token.yml", "user.yml"]
    for file in ("guards.yml", "bind.yml", "token.yml"):
        for entry in tasks(file):
            modules = {k for k in entry if k.startswith("ansible.builtin.")}
            assert modules <= {
                "ansible.builtin.assert",
                "ansible.builtin.set_fact",
                "ansible.builtin.include_vars",
                "ansible.builtin.command",
            }, entry["name"]
            if "ansible.builtin.command" in entry:
                assert entry["changed_when"] is False


def test_unit_runs_the_current_release_and_restarts_on_failure():
    service = unit()["Service"]
    assert service["ExecStart"] == "/home/mascotte/mlc-releases/current/.venv/bin/mlc-agent"
    assert service["WorkingDirectory"] == "/home/mascotte/mlc-releases/current"
    assert service["EnvironmentFile"] == "/etc/moonlight-control/mlc-agent.env"
    assert service["Restart"] == "on-failure"
    assert unit()["Install"]["WantedBy"] == "default.target"


def test_unit_holds_no_token_or_bind_and_the_env_file_holds_both():
    text = render_text("mlc-agent.service.j2")
    assert TOKEN not in text
    assert "MLC_" not in text
    assert render_text("mlc-agent.env.j2").splitlines() == [
        "MLC_BIND=100.100.7.7",
        "MLC_PORT=8787",
        f"MLC_TOKEN={TOKEN}",
    ]


def test_env_file_is_0600_for_the_agent_user_and_never_logged():
    env = task("unit.yml", "Write the agent bind address and token for the user unit only")
    template = env["ansible.builtin.template"]
    assert template["mode"] == "0600"
    assert template["owner"] == template["group"] == "{{ agent_service_user }}"
    assert env["no_log"] is True
    assert env["diff"] is False
    assert env["notify"] == "Restart the agent"
    vault = task("token.yml", "Load the agent token from Ansible Vault")
    assert vault["no_log"] is True
    assert "vault_mlc_agent_token" in load("defaults/main.yml")["agent_service_token"]


def test_unit_is_root_owned_and_reloads_then_restarts():
    installed = task("unit.yml", "Install the agent user unit")
    assert (
        installed["ansible.builtin.template"]["owner"],
        installed["ansible.builtin.template"]["mode"],
    ) == ("root", "0644")
    assert installed["notify"] == ["Reload the agent user's systemd manager", "Restart the agent"]
    handlers = [h["name"] for h in load("handlers/main.yml")]
    assert handlers == ["Reload the agent user's systemd manager", "Restart the agent"]


def test_release_is_checked_out_at_the_ref_and_synced_frozen():
    checkout = task("release.yml", "Check out this repo at the pinned ref")["ansible.builtin.git"]
    assert checkout["version"] == "{{ agent_service_ref }}"
    assert checkout["dest"] == "{{ agent_service_releases }}/{{ agent_service_ref }}"
    sync = task("release.yml", "Install the release's locked dependencies")[
        "ansible.builtin.command"
    ]
    assert sync["argv"][1:4] == ["sync", "--frozen", "--no-dev"]
    assert sync["chdir"] == "{{ agent_service_releases }}/{{ agent_service_ref }}"
    assert (
        load("vars/main.yml")["agent_service_releases"] == "{{ agent_service_home }}/mlc-releases"
    )
    download = task("release.yml", "Download the pinned uv")["ansible.builtin.get_url"]
    assert download["checksum"] == "sha256:{{ agent_service_uv_sha256 }}"
    assert len(load("defaults/main.yml")["agent_service_uv_sha256"]) == 64


def test_links_are_switched_by_one_rename():
    stage, swap = tasks("link.yml")
    assert stage["ansible.builtin.command"]["argv"] == [
        "ln",
        "-sfn",
        "{{ agent_service_link_target }}",
        "{{ agent_service_link }}.next",
    ]
    assert swap["ansible.builtin.command"]["argv"] == [
        "mv",
        "-T",
        "{{ agent_service_link }}.next",
        "{{ agent_service_link }}",
    ]
    assert swap["notify"] == "Restart the agent"


def test_rollback_swaps_current_and_previous():
    current = task("rollback.yml", "Point current at the previous release")
    previous = task("rollback.yml", "Keep the rolled-back release as previous")
    assert current["vars"] == {
        "agent_service_link": "{{ agent_service_current }}",
        "agent_service_link_target": "{{ agent_service_rollback_previous.stat.lnk_target }}",
    }
    assert previous["vars"] == {
        "agent_service_link": "{{ agent_service_previous }}",
        "agent_service_link_target": "{{ agent_service_rollback_current.stat.lnk_target }}",
    }
    main = {t["name"]: t for t in tasks("main.yml")}
    assert main["Switch back to the previous release"]["when"] == "agent_service_rollback | bool"
    assert (
        main["Install the release at the pinned ref"]["when"] == "not agent_service_rollback | bool"
    )


def test_nothing_in_the_role_mentions_live_mode():
    for path in ROLE.rglob("*"):
        if path.is_file():
            assert "live" not in path.read_text().lower(), path


def test_playbook_is_not_imported_by_site_yml():
    assert "agent_service" not in (ANSIBLE / "site.yml").read_text()


def test_playbook_passes_syntax_check():
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BIN / "ansible-playbook"), "--syntax-check", "-i", "localhost,", "agent_service.yml"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
