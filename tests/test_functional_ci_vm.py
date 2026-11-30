import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
BIN = Path(sys.executable).parent


def run_play(tmp_path, tasks, extra_vars=None):
    playbook = tmp_path / "play.yml"
    playbook.write_text(
        yaml.safe_dump([{"name": "probe", "hosts": "all", "gather_facts": False, "tasks": tasks}])
    )
    argv = [
        str(BIN / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
        str(playbook),
    ]
    if extra_vars is not None:
        argv += ["-e", json.dumps(extra_vars)]
    return subprocess.run(  # noqa: S603 - fixed argv built from repo paths
        argv,
        cwd=tmp_path,
        env={
            **os.environ,
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_ROLES_PATH": str(ANSIBLE / "roles"),
            "ANSIBLE_COLLECTIONS_PATH": str(ANSIBLE / ".collections"),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def recap(output):
    match = re.search(r"localhost\s+:\s+ok=(\d+)\s+changed=(\d+)\s+\S+\s+failed=(\d+)", output)
    assert match, output
    return tuple(int(n) for n in match.groups())


CI_VM = [{"ansible.builtin.include_role": {"name": "ci_vm"}}]


@pytest.mark.parametrize(
    "overrides",
    [
        {"ci_vm_runner_labels": ["self-hosted", "linux", "control", "moonlight"]},
        {"ci_vm_runner_labels": ["self-hosted", "linux"]},
        {"ci_vm_runners": ["control-pc", "control-pc"]},
        {"ci_vm_runner_label": "moonlight", "ci_vm_runner_labels": ["moonlight"]},
    ],
    ids=["moonlight-label", "missing-control", "duplicate-runner", "moonlight-required"],
)
def test_ci_vm_refuses_bad_runner_config_before_touching_the_host(tmp_path, overrides):
    result = run_play(tmp_path, CI_VM, overrides)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Require CI labels, never the moonlight label" in output
    assert "Install docker, git and snapd" not in output
    ok, changed, failed = recap(output)
    assert (changed, failed) == (0, 1)


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "github_runner_required_label": "control",
            "github_runner_labels": ["self-hosted", "linux", "moonlight"],
        },
        {"github_runner_labels": ["self-hosted", "linux", "control"]},
        {"github_runner_user": "root"},
    ],
    ids=["control-missing", "laptop-without-moonlight", "root-user"],
)
def test_runner_role_refuses_wrong_label_or_root_before_touching_the_host(tmp_path, overrides):
    result = run_play(
        tmp_path, [{"ansible.builtin.include_role": {"name": "github_runner"}}], overrides
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Require the runner's own label and a non-root runner user" in output
    assert "Create the runner group" not in output
    assert recap(output)[1:] == (0, 1)


def test_ci_vm_playbook_installs_docker_before_any_runner_joins_the_docker_group():
    result = subprocess.run(  # noqa: S603 - fixed argv built from repo paths
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "tests/base-inventory.yml",
            "ci_vm.yml",
            "--list-tasks",
        ],
        cwd=ANSIBLE,
        env={**os.environ, "ANSIBLE_NOCOLOR": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    names = re.findall(r"ci_vm : (.+?)\tTAGS", result.stdout)
    order = [
        "Require CI labels, never the moonlight label",
        "Install docker, git and snapd",
        "Publish container ports on loopback only",
        "Start docker at boot",
        "Install pwsh from the snap store",
        "Download the pinned uv release",
        "Install, register and start each runner",
    ]
    assert [names.index(n) for n in order] == sorted(names.index(n) for n in order)


def test_ci_vm_defaults_give_every_runner_the_docker_group_and_the_control_label():
    defaults = yaml.safe_load((ANSIBLE / "roles" / "ci_vm" / "defaults" / "main.yml").read_text())
    assert defaults["ci_vm_runner_groups"] == ["docker"]
    assert "docker.io" in defaults["ci_vm_packages"]
    assert defaults["ci_vm_runner_label"] == "control"
    assert "moonlight" not in defaults["ci_vm_runner_labels"]
    assert len(defaults["ci_vm_runners"]) == 3


def test_ci_vm_role_holds_no_github_token_or_vault_reference():
    for path in (ANSIBLE / "roles" / "ci_vm").rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert not re.search(r"gh[pousr]_[A-Za-z0-9]{20,}", text), path
            assert "github_runner_token" not in text, path
            assert "vault" not in text.lower(), path


def test_daemon_json_has_no_wildcard_or_tcp_host():
    daemon = json.loads((ANSIBLE / "roles" / "ci_vm" / "templates" / "daemon.json.j2").read_text())
    assert daemon == {"ip": "127.0.0.1"}
