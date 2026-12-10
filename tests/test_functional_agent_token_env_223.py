import os
import stat
import subprocess
from pathlib import Path

import yaml
from test_tailscale_agent_env_render import (
    BIN,
    IP,
    TOKEN,
    VAULT_PASSWORD,
    env_file,
    needs_ansible,
    output,
    tree_for,
)

from mlc.agent.auth import load_token

NEW_TOKEN = "fedcba9876543210" * 4


def fake_tailscale(tmp_path: Path, ip: str = IP) -> Path:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    fake = fake_bin / "tailscale"
    fake.write_text(f'#!/bin/sh\n[ "$1 $2" = "ip -4" ] && echo {ip}\n')
    fake.chmod(0o755)
    return fake_bin


def set_vault(tmp_path: Path, tree: Path, text: str) -> None:
    plain = tree / "secrets" / "vault.yml"
    plain.write_text(text)
    (tmp_path / "vault-pass").write_text(VAULT_PASSWORD)
    subprocess.run(  # noqa: S603
        [str(BIN / "ansible-vault"), "encrypt", "--vault-password-file"]
        + [str(tmp_path / "vault-pass"), str(plain)],
        capture_output=True,
        check=True,
        timeout=60,
    )


def play(tmp_path: Path, tree: Path, *args: str, ip: str = IP) -> subprocess.CompletedProcess:
    fake_bin = fake_tailscale(tmp_path, ip)
    vault_args = (
        ["--vault-password-file", str(tmp_path / "vault-pass")]
        if (tree / "secrets" / "vault.yml").exists()
        else []
    )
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


def recap_changed(result: subprocess.CompletedProcess) -> int:
    line = next(x for x in result.stdout.splitlines() if x.startswith("localhost") and "ok=" in x)
    return int(line.split("changed=")[1].split()[0])


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@needs_ansible
def test_second_run_with_the_same_token_changes_nothing_and_hides_it(tmp_path):
    tree = tree_for(tmp_path, {"vault_mlc_agent_token": TOKEN})
    first = play(tmp_path, tree)
    assert first.returncode == 0, output(first)
    second = play(tmp_path, tree, "--diff", "-vvv")
    assert second.returncode == 0, output(second)
    assert recap_changed(second) == 0
    assert env_file(tmp_path).read_text() == f"MLC_BIND={IP}\nMLC_TOKEN={TOKEN}\n"
    assert TOKEN not in output(second)


@needs_ansible
def test_rotated_token_is_written_and_neither_old_nor_new_is_shown(tmp_path):
    tree = tree_for(tmp_path, {"vault_mlc_agent_token": TOKEN})
    assert play(tmp_path, tree).returncode == 0
    set_vault(tmp_path, tree, yaml.safe_dump({"vault_mlc_agent_token": NEW_TOKEN}))
    result = play(tmp_path, tree, "--diff", "-vvv")
    assert result.returncode == 0, output(result)
    assert recap_changed(result) == 1
    path = env_file(tmp_path)
    assert path.read_text() == f"MLC_BIND={IP}\nMLC_TOKEN={NEW_TOKEN}\n"
    assert mode_of(path) == 0o600
    assert TOKEN not in output(result)
    assert NEW_TOKEN not in output(result)


@needs_ansible
def test_check_mode_with_diff_writes_nothing_and_hides_both_tokens(tmp_path):
    tree = tree_for(tmp_path, {"vault_mlc_agent_token": TOKEN})
    assert play(tmp_path, tree).returncode == 0
    set_vault(tmp_path, tree, yaml.safe_dump({"vault_mlc_agent_token": NEW_TOKEN}))
    result = play(tmp_path, tree, "--check", "--diff", "-vvv")
    assert env_file(tmp_path).read_text() == f"MLC_BIND={IP}\nMLC_TOKEN={TOKEN}\n"
    assert TOKEN not in output(result)
    assert NEW_TOKEN not in output(result)


@needs_ansible
def test_a_bad_token_on_rotation_keeps_the_working_env_file(tmp_path):
    tree = tree_for(tmp_path, {"vault_mlc_agent_token": TOKEN})
    assert play(tmp_path, tree).returncode == 0
    bad = "too-short-token"
    set_vault(tmp_path, tree, yaml.safe_dump({"vault_mlc_agent_token": bad}))
    result = play(tmp_path, tree, "--diff", "-vvv")
    assert result.returncode != 0
    assert "vault_mlc_agent_token" in output(result)
    assert bad not in output(result)
    path = env_file(tmp_path)
    assert path.read_text() == f"MLC_BIND={IP}\nMLC_TOKEN={TOKEN}\n"
    assert mode_of(path) == 0o600


@needs_ansible
def test_a_non_tailscale_address_stops_before_the_token_is_written(tmp_path):
    tree = tree_for(tmp_path, {"vault_mlc_agent_token": TOKEN})
    result = play(tmp_path, tree, "-vvv", ip="0.0.0.0")  # noqa: S104 address the role must refuse
    assert result.returncode != 0
    assert "not a Tailscale address" in output(result)
    assert not env_file(tmp_path).exists()
    assert TOKEN not in output(result)


@needs_ansible
def test_token_given_as_an_extra_var_is_used_without_a_vault(tmp_path):
    tree = tree_for(tmp_path, None)
    result = play(tmp_path, tree, "-e", f"tailscale_agent_token={NEW_TOKEN}")
    assert result.returncode == 0, output(result)
    env = dict(line.split("=", 1) for line in env_file(tmp_path).read_text().splitlines())
    assert env == {"MLC_BIND": IP, "MLC_TOKEN": NEW_TOKEN}
    assert load_token(env) == NEW_TOKEN


@needs_ansible
def test_an_unquoted_all_digit_vault_token_is_written_digit_for_digit(tmp_path):
    digits = "1234567890" * 4
    tree = tree_for(tmp_path, None)
    set_vault(tmp_path, tree, f"vault_mlc_agent_token: {digits}\n")
    result = play(tmp_path, tree)
    assert result.returncode == 0, output(result)
    env = dict(line.split("=", 1) for line in env_file(tmp_path).read_text().splitlines())
    assert load_token(env) == digits
    assert digits not in output(result)
