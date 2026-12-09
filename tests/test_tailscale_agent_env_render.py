import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mlc.agent.auth import TokenError, load_token

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
AGENT_BIND = ANSIBLE / "roles" / "tailscale" / "tasks" / "agent_bind.yml"
BIN = Path(sys.executable).parent
needs_ansible = pytest.mark.skipif(
    not (BIN / "ansible-playbook").exists(), reason="ansible not installed"
)

IP = "100.101.102.103"
TOKEN = "0123456789abcdef" * 4
VAULT_PASSWORD = "render-test-only"  # noqa: S105 throwaway password for a vault made inside the test

PLAY = """- hosts: localhost
  connection: local
  gather_facts: false
  vars_files:
    - roles/tailscale/defaults/main.yml
    - group_vars/laptops/tailscale.yml
  tasks:
    - ansible.builtin.include_tasks: roles/tailscale/tasks/agent_bind.yml
"""


def tree_for(tmp_path: Path, vault: dict | None) -> Path:
    tree = tmp_path / "ansible"
    shutil.copytree(ANSIBLE, tree, ignore=shutil.ignore_patterns(".collections", "tests"))
    (tree / "secrets" / "vault.yml").unlink()
    if vault is not None:
        plain = tree / "secrets" / "vault.yml"
        plain.write_text(yaml.safe_dump(vault))
        (tmp_path / "vault-pass").write_text(VAULT_PASSWORD)
        subprocess.run(  # noqa: S603
            [str(BIN / "ansible-vault"), "encrypt", "--vault-password-file"]
            + [str(tmp_path / "vault-pass"), str(plain)],
            capture_output=True,
            check=True,
            timeout=60,
        )
    if os.geteuid() != 0:
        bind = tree / "roles" / "tailscale" / "tasks" / "agent_bind.yml"
        user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout  # noqa: S607
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout  # noqa: S607
        text = bind.read_text().replace("owner: root", f"owner: {user.strip()}")
        bind.write_text(text.replace("group: root", f"group: {group.strip()}"))
    (tree / "pb.yml").write_text(PLAY)
    return tree


def render(tmp_path: Path, *args: str, vault: dict | None = None) -> subprocess.CompletedProcess:
    tree = tree_for(tmp_path, vault)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake = fake_bin / "tailscale"
    fake.write_text(f'#!/bin/sh\n[ "$1 $2" = "ip -4" ] && echo {IP}\n')
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    vault_args = ["--vault-password-file", str(tmp_path / "vault-pass")] if vault else []
    return subprocess.run(  # noqa: S603
        [str(BIN / "ansible-playbook"), "-i", "localhost,", "pb.yml", *vault_args]
        + ["-e", f"tailscale_agent_env_file={env_file(tmp_path)}", *args],
        cwd=tree,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_VAULT")},
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "ANSIBLE_NOCOLOR": "1",
        },
        check=False,
    )


def env_file(tmp_path: Path) -> Path:
    return tmp_path / "etc" / "moonlight-control" / "agent.env"


def output(result: subprocess.CompletedProcess) -> str:
    return result.stdout + result.stderr


@needs_ansible
def test_token_from_the_vault_is_rendered_root_only_and_never_shown(tmp_path):
    result = render(tmp_path, "--diff", "-vvv", vault={"vault_mlc_agent_token": TOKEN})
    assert result.returncode == 0, output(result)
    path = env_file(tmp_path)
    assert path.read_text() == f"MLC_BIND={IP}\nMLC_TOKEN={TOKEN}\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert TOKEN not in output(result)
    assert TOKEN[:16] * 2 not in output(result)


@needs_ansible
def test_rendered_env_file_starts_the_agent_token_check(tmp_path):
    result = render(tmp_path, vault={"vault_mlc_agent_token": TOKEN})
    assert result.returncode == 0, output(result)
    env = dict(line.split("=", 1) for line in env_file(tmp_path).read_text().splitlines())
    assert load_token(env) == TOKEN


@needs_ansible
def test_an_old_world_readable_env_file_is_tightened_to_0600(tmp_path):
    path = env_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(f"MLC_BIND={IP}\n")
    path.chmod(0o644)
    result = render(tmp_path, vault={"vault_mlc_agent_token": TOKEN})
    assert result.returncode == 0, output(result)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert f"MLC_TOKEN={TOKEN}\n" in path.read_text()


@needs_ansible
def test_without_a_vault_token_the_deploy_stops_before_writing(tmp_path):
    result = render(tmp_path)
    assert result.returncode != 0
    assert "put `openssl rand -hex 32` in vault_mlc_agent_token" in output(result)
    assert not env_file(tmp_path).exists()


@needs_ansible
@pytest.mark.parametrize("bad", ["short-token-12345", "a" * 31 + " " + "b" * 8, "ż" * 40])
def test_a_token_the_agent_would_refuse_stops_the_deploy_without_showing_it(tmp_path, bad):
    result = render(tmp_path, "--diff", "-vvv", vault={"vault_mlc_agent_token": bad})
    assert result.returncode != 0
    assert "vault_mlc_agent_token" in output(result)
    assert bad not in output(result)
    assert not env_file(tmp_path).exists()


def role_token_pattern() -> re.Pattern:
    tasks = yaml.safe_load(AGENT_BIND.read_text())
    check = next(t for t in tasks if t.get("name") == "Require an agent token the agent accepts")
    condition = check["ansible.builtin.assert"]["that"][0]
    assert "match_type='fullmatch'" in condition
    return re.compile(re.search(r"regex\('(.+?)'", condition).group(1))


@pytest.mark.parametrize(
    "token",
    [
        TOKEN,
        "x" * 32,
        "x" * 31,
        "",
        "x" * 32 + "\n",
        "x" * 16 + " " + "x" * 16,
        "x" * 16 + "\t" + "x" * 16,
        "é" * 32,
        "x" * 31 + "\x7f",
        "A-z_0~9!" * 4,
    ],
)
def test_the_role_never_accepts_a_token_the_agent_refuses(token):
    accepted_by_role = role_token_pattern().fullmatch(token) is not None
    try:
        load_token({"MLC_TOKEN": token})
        accepted_by_agent = True
    except TokenError:
        accepted_by_agent = False
    assert not accepted_by_role or accepted_by_agent
    if token in (TOKEN, "x" * 32, "A-z_0~9!" * 4):
        assert accepted_by_role
