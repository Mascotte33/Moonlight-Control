import binascii
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
VAULT = ANSIBLE / "secrets" / "vault.yml"
CONVERGE = REPO / "scripts" / "ci" / "ansible-converge.sh"
INVENTORY_BIN = Path(sys.executable).parent / "ansible-inventory"
ADHOC_BIN = Path(sys.executable).parent / "ansible"

needs_ansible = pytest.mark.skipif(not INVENTORY_BIN.exists(), reason="ansible not installed")


def laptop_vars(tree: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603
        [str(INVENTORY_BIN), "-i", "tests/base-inventory.yml", "--host", "mint-sim", *args],
        cwd=tree,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_VAULT")},
            "ANSIBLE_NOCOLOR": "1",
        },
    )


TARGET = "mlc-ansible-target-1a2b3c4d"


@needs_ansible
def test_each_converge_run_targets_its_own_container(tree_without_vault):
    shown = subprocess.run(  # noqa: S603
        [str(ADHOC_BIN), "mint-sim", "-i", "tests/base-inventory.yml", "-m", "debug"]
        + ["-a", "var=ansible_host", "-e", "ansible_connection=local"],
        cwd=tree_without_vault,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "ANSIBLE_NOCOLOR": "1", "MLC_ANSIBLE_TARGET": TARGET},
    )
    assert f'"ansible_host": "{TARGET}"' in shown.stdout, shown.stdout + shown.stderr
    script = CONVERGE.read_text()
    assert 'name="mlc-ansible-target-$(od -An -N4 -tx1 /dev/urandom' in script
    assert 'export MLC_ANSIBLE_TARGET="$name"' in script


@pytest.fixture
def tree_without_vault(tmp_path):
    tree = tmp_path / "ansible"
    shutil.copytree(ANSIBLE, tree, ignore=shutil.ignore_patterns("vault.yml", ".collections"))
    return tree


def test_vault_is_a_well_formed_aes256_envelope_with_no_plaintext():
    header, *body = VAULT.read_text().split()
    assert header == "$ANSIBLE_VAULT;1.1;AES256"
    assert all(re.fullmatch(r"[0-9a-f]+", line) for line in body)
    salt, hmac, ciphertext = binascii.unhexlify("".join(body)).split(b"\n")
    assert len(binascii.unhexlify(salt)) == 32
    assert len(binascii.unhexlify(hmac)) == 32
    assert len(binascii.unhexlify(ciphertext)) % 16 == 0
    assert len(binascii.unhexlify(ciphertext)) >= 32


@needs_ansible
def test_laptop_vars_resolve_without_the_vault_password():
    result = laptop_vars(ANSIBLE)
    assert result.returncode == 0, result.stderr
    assert "tskey-" not in result.stdout + result.stderr


def test_only_the_tailscale_play_loads_the_vault():
    loaders = [
        p.relative_to(ANSIBLE).as_posix()
        for p in ANSIBLE.rglob("*.yml")
        if ".collections" not in p.parts and "secrets/vault.yml" in p.read_text()
    ]
    assert sorted(loaders) == [
        "roles/agent_service/tasks/token.yml",
        "roles/tailscale/tasks/agent_bind.yml",
        "roles/tailscale/tasks/join.yml",
    ]
    assert not list((ANSIBLE / "group_vars").rglob("vault*"))


@needs_ansible
@pytest.mark.parametrize("playbook", ["base.yml", "arduino_udev.yml"])
def test_playbooks_pass_syntax_check_with_the_vault_present_and_no_password(playbook):
    result = subprocess.run(  # noqa: S603
        [
            str(Path(sys.executable).parent / "ansible-playbook"),
            "-i",
            "tests/base-inventory.yml",
            "--syntax-check",
            playbook,
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_VAULT")},
            "ANSIBLE_NOCOLOR": "1",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


@needs_ansible
def test_a_wrong_vault_password_does_not_decrypt(tmp_path):
    wrong = tmp_path / "wrong.vault-pass"
    wrong.write_text("not-the-password\n")
    result = subprocess.run(  # noqa: S603
        [
            str(Path(sys.executable).parent / "ansible-vault"),
            "view",
            "--vault-password-file",
            str(wrong),
            str(VAULT),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode != 0
    assert "Decryption failed" in result.stderr + result.stdout
    assert "tskey-" not in result.stdout + result.stderr


@needs_ansible
def test_tree_without_the_vault_falls_back_to_an_empty_key(tree_without_vault):
    result = subprocess.run(  # noqa: S603
        [
            str(ADHOC_BIN),
            "mint-sim",
            "-i",
            "tests/base-inventory.yml",
            "-m",
            "ansible.builtin.debug",
            "-a",
            "var=tailscale_authkey",
            "-e",
            "ansible_connection=local",
        ],
        cwd=tree_without_vault,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "ANSIBLE_NOCOLOR": "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    shown = json.loads(result.stdout.split("=>", 1)[1])
    assert shown["tailscale_authkey"] == ""


def test_converge_drops_the_vault_before_any_playbook_runs():
    script = CONVERGE.read_text()
    copy = script.index('cp -r "$ansible_dir" "$play_dir"')
    drop = script.index('rm -f "$play_dir"/secrets/vault.yml')
    first_play = script.index("refused base_autologin_user")
    assert copy < drop < first_play
    playbook_fn = re.search(r"playbook\(\) \{\n(.*?)\n\}", script, re.S).group(1)
    assert 'cd "$play_dir"' in playbook_fn
    assert 'cd "$ansible_dir"' not in playbook_fn


def test_converge_glob_matches_every_tracked_vault_file():
    tracked = subprocess.run(  # noqa: S603
        ["git", "ls-files", "infra/ansible"],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    vaults = [
        n for n in tracked if (REPO / n).read_text(errors="ignore").startswith("$ANSIBLE_VAULT")
    ]
    assert vaults
    for name in vaults:
        assert re.fullmatch(r"infra/ansible/secrets/vault\.yml", name), name


def test_vault_password_is_never_configured_from_the_repo():
    config = configparser.ConfigParser()
    config.read(ANSIBLE / "ansible.cfg")
    assert not config.has_option("defaults", "vault_password_file")
    assert not config.has_option("defaults", "vault_identity_list")
    ignored = subprocess.run(  # noqa: S603
        ["git", "check-ignore", "-q", "infra/ansible/laptops.vault-pass"],  # noqa: S607
        cwd=REPO,
        check=False,
    )
    assert ignored.returncode == 0


def test_ansible_parses_the_vault_envelope_and_mac():
    vault = pytest.importorskip("ansible.parsing.vault")
    vaulttext, version, cipher, vault_id = vault.parse_vaulttext_envelope(VAULT.read_bytes())
    assert (version, cipher, vault_id) == (b"1.1", "AES256", "default")
    ciphertext, salt, mac = vault.parse_vaulttext(vaulttext)
    assert len(salt) == 32
    assert re.fullmatch(rb"[0-9a-f]{64}", mac)
    assert len(ciphertext) >= 32
    assert len(ciphertext) % 16 == 0


def test_vault_has_the_layout_ansible_vault_writes():
    raw = VAULT.read_text()
    assert raw.endswith("\n")
    assert not raw.endswith("\n\n")
    body = raw.splitlines()[1:]
    assert all(len(line) == 80 for line in body[:-1])
    assert 0 < len(body[-1]) <= 80


@needs_ansible
def test_inventory_default_target_unchanged_without_env(tree_without_vault):
    env = {k: v for k, v in os.environ.items() if k != "MLC_ANSIBLE_TARGET"}
    env["ANSIBLE_NOCOLOR"] = "1"
    shown = subprocess.run(  # noqa: S603
        [str(ADHOC_BIN), "mint-sim", "-i", "tests/base-inventory.yml", "-m", "debug"]
        + ["-a", "var=ansible_host", "-e", "ansible_connection=local"],
        cwd=tree_without_vault,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert '"ansible_host": "mlc-ansible-target"' in shown.stdout, shown.stdout + shown.stderr


def test_converge_name_suffix_differs_between_runs():
    cmd = "od -An -N4 -tx1 /dev/urandom | tr -d ' \\n'"
    names = {
        subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, check=True).stdout  # noqa: S603, S607
        for _ in range(5)
    }
    assert len(names) == 5
    assert all(len(n) == 8 for n in names)
