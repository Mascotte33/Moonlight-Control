import binascii
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "agent_service"
VAULT = ANSIBLE / "secrets" / "vault.yml"
BIN = Path(sys.executable).parent
TOKEN = "3f" * 32
AUTHKEY = "authkey-functest-281-" + "b" * 30
PASSWORD = os.urandom(16).hex()

needs_ansible = pytest.mark.skipif(
    not (BIN / "ansible-playbook").exists(), reason="ansible not installed"
)


def write_vault(tree: Path, values: dict, password_file: Path) -> None:
    secrets = tree / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    plain = secrets / "vault.yml"
    plain.write_text(yaml.safe_dump(values))
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-vault"),
            "encrypt",
            "--vault-password-file",
            str(password_file),
            str(plain),
        ],
        check=True,
        capture_output=True,
        env=clean_env(),
    )
    assert plain.read_text().startswith("$ANSIBLE_VAULT;1.1;AES256")


def clean_env() -> dict:
    return {
        **{k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_VAULT")},
        "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
        "ANSIBLE_NOCOLOR": "1",
    }


def run_token(tree: Path, password_file: Path | None) -> subprocess.CompletedProcess:
    play = tree / "play.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "agent token from the vault",
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars_files": [str(ROLE / "defaults" / "main.yml")],
                    "tasks": [
                        {"ansible.builtin.import_tasks": str(ROLE / "tasks" / "token.yml")},
                        {
                            "ansible.builtin.debug": {
                                "msg": "TOKEN_LEN={{ agent_service_token | length }}"
                            }
                        },
                    ],
                }
            ]
        )
    )
    argv = [str(BIN / "ansible-playbook"), "-i", "localhost,", "-c", "local", str(play)]
    if password_file is not None:
        argv[1:1] = ["--vault-password-file", str(password_file)]
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        argv, cwd=tree, capture_output=True, text=True, env=clean_env(), timeout=100
    )


@pytest.fixture
def password_file(tmp_path):
    path = tmp_path / "pass"
    path.write_text(PASSWORD)
    return path


@needs_ansible
def test_vault_with_both_keys_feeds_the_token_role_without_printing_secrets(
    tmp_path, password_file
):
    tree = tmp_path / "tree"
    write_vault(
        tree, {"vault_mlc_agent_token": TOKEN, "vault_tailscale_authkey": AUTHKEY}, password_file
    )
    done = run_token(tree, password_file)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "TOKEN_LEN=64" in done.stdout
    assert TOKEN not in done.stdout + done.stderr
    assert AUTHKEY not in done.stdout + done.stderr


@needs_ansible
def test_vault_with_only_the_tailscale_key_fails_and_names_the_token_key(tmp_path, password_file):
    tree = tmp_path / "tree"
    write_vault(tree, {"vault_tailscale_authkey": AUTHKEY}, password_file)
    done = run_token(tree, password_file)
    assert done.returncode != 0
    assert "vault_mlc_agent_token" in done.stdout
    assert AUTHKEY not in done.stdout + done.stderr


@needs_ansible
def test_committed_vault_without_a_password_stops_before_any_change(tmp_path):
    tree = tmp_path / "tree"
    (tree / "secrets").mkdir(parents=True)
    shutil.copy(VAULT, tree / "secrets" / "vault.yml")
    done = run_token(tree, None)
    assert done.returncode != 0
    assert "TOKEN_LEN=" not in done.stdout
    assert "changed=" not in done.stdout or "changed=0" in done.stdout


def test_committed_vault_ciphertext_grew_past_a_single_key_payload():
    header, *body = VAULT.read_text().split()
    assert header == "$ANSIBLE_VAULT;1.1;AES256"
    ciphertext = binascii.unhexlify(binascii.unhexlify("".join(body)).split(b"\n")[2])
    two_keys = len(f"vault_mlc_agent_token: {'0' * 64}\nvault_tailscale_authkey: x\n")
    assert len(ciphertext) >= two_keys


def test_no_tracked_file_outside_the_vault_holds_a_64_hex_agent_token():
    listing = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "ls-files", "-z"],  # noqa: S607 - git from PATH, as in the other repo tests
        cwd=ANSIBLE.parents[1],
        capture_output=True,
        check=True,
    )
    tracked = listing.stdout.decode().split("\0")
    pattern = re.compile(r"(?i)(token|MLC_TOKEN)\W{0,4}[\"']?([0-9a-f]{64})\b")
    hits = []
    for name in filter(None, tracked):
        path = ANSIBLE.parents[1] / name
        if name == "infra/ansible/secrets/vault.yml" or not path.is_file():
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        hits += [f"{name}: {m.group(0)[:20]}" for m in pattern.finditer(text)]
    assert not hits, hits
