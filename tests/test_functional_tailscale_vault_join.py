import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
PLAYBOOK_BIN = Path(sys.executable).parent / "ansible-playbook"
needs_ansible = pytest.mark.skipif(not PLAYBOOK_BIN.exists(), reason="ansible not installed")

PLAY = """- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    tailscale_authkey: "{{ vault_tailscale_authkey | default('') }}"
  tasks:
    - ansible.builtin.include_tasks: roles/tailscale/tasks/join.yml
"""


def run_join(tmp_path: Path, state: str, with_vault: bool) -> subprocess.CompletedProcess:
    tree = tmp_path / "ansible"
    shutil.copytree(ANSIBLE, tree, ignore=shutil.ignore_patterns(".collections"))
    if not with_vault:
        (tree / "secrets" / "vault.yml").unlink()
    (tree / "pb.yml").write_text(PLAY)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "tailscale"
    fake.write_text(
        '#!/bin/sh\nif [ "$1" = status ]; then echo "{\\"BackendState\\":\\"$TS_STATE\\"}"; fi\n'
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_VAULT")},
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TS_STATE": state,
        "ANSIBLE_NOCOLOR": "1",
    }
    return subprocess.run(  # noqa: S603
        [str(PLAYBOOK_BIN), "-i", "localhost,", "pb.yml"],
        cwd=tree,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )


@needs_ansible
def test_joined_node_never_touches_the_vault(tmp_path):
    result = run_join(tmp_path, "Running", with_vault=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ecrypt" not in result.stdout + result.stderr


@needs_ansible
def test_unjoined_node_with_vault_but_no_password_fails_without_leaking(tmp_path):
    result = run_join(tmp_path, "NeedsLogin", with_vault=True)
    assert result.returncode != 0
    assert "tskey-" not in result.stdout + result.stderr
    assert "$ANSIBLE_VAULT" not in result.stdout + result.stderr


@needs_ansible
def test_unjoined_node_without_vault_falls_back_to_empty_and_asks_for_a_key(tmp_path):
    result = run_join(tmp_path, "NeedsLogin", with_vault=False)
    assert result.returncode != 0
    assert "tailscale_authkey is empty" in result.stdout + result.stderr
