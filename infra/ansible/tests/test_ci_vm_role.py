import json
import re
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
REPO = ANSIBLE.parents[1]
ROLE = ANSIBLE / "roles" / "ci_vm"
RUNNER_ROLE = ANSIBLE / "roles" / "github_runner"
BIN = Path(sys.executable).parent
REGISTRATION_TOKEN = re.compile(r"\bA[A-Z0-9]{28}\b")
JINJA = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)  # noqa: S701 - renders a systemd unit, not HTML


def defaults() -> dict:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def task_file(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def runner_vars(name: str) -> dict:
    (include,) = [t for t in task_file("runner.yml") if "ansible.builtin.include_role" in t]
    values = {**yaml.safe_load((RUNNER_ROLE / "defaults" / "main.yml").read_text()), **defaults()}
    values["ci_vm_runner"] = name
    rendered = {}
    for key, value in include["vars"].items():
        whole = re.fullmatch(r"\{\{ (.+) \}\}", value)
        rendered[key] = (
            JINJA.compile_expression(whole[1])(**values)
            if whole
            else JINJA.from_string(value).render(**values)
        )
    return {**values, **rendered}


def unit(name: str) -> str:
    template = (RUNNER_ROLE / "templates" / "actions-runner.service.j2").read_text()
    return JINJA.from_string(template).render(**runner_vars(name))


@pytest.mark.parametrize(
    "playbook", ["ci_vm.yml", "tests/ci-vm-install.yml", "tests/ci-vm-verify.yml"]
)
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


def test_playbook_applies_the_role_to_the_ci_group_only():
    (play,) = yaml.safe_load((ANSIBLE / "ci_vm.yml").read_text())
    assert play["hosts"] == "ci"
    assert play["become"] is True
    assert play["roles"] == [{"role": "ci_vm"}]
    assert "ci_vm" not in (ANSIBLE / "site.yml").read_text()


def test_role_installs_pwsh_from_the_snap_store():
    (install,) = task_file("pwsh.yml")
    command = install["ansible.builtin.command"]
    assert command["argv"] == ["snap", "install", "{{ ci_vm_pwsh_snap }}", "--classic"]
    assert command["creates"] == "/snap/bin/pwsh"
    assert defaults()["ci_vm_pwsh_snap"] == "powershell"
    assert "snapd" in defaults()["ci_vm_packages"]
    assert {"name": "Install pwsh", "ansible.builtin.import_tasks": "pwsh.yml"} in task_file(
        "main.yml"
    )


def test_role_installs_docker_and_starts_it_at_boot():
    assert {"docker.io", "docker-buildx", "git"} <= set(defaults()["ci_vm_packages"])
    (start,) = [t for t in task_file("docker.yml") if "ansible.builtin.systemd_service" in t]
    assert start["ansible.builtin.systemd_service"] == {
        "name": "docker",
        "state": "started",
        "enabled": True,
    }


def test_role_installs_three_runners_through_the_runner_role():
    assert defaults()["ci_vm_runners"] == ["control-pc", "control-pc-2", "control-pc-3"]
    (loop,) = task_file("runners.yml")
    assert loop["ansible.builtin.include_tasks"] == "runner.yml"
    assert loop["loop"] == "{{ ci_vm_runners }}"
    assert {
        "name": "Install the runners",
        "ansible.builtin.import_tasks": "runners.yml",
    } in task_file("main.yml")


@pytest.mark.parametrize("name", ["control-pc", "control-pc-2", "control-pc-3"])
def test_every_runner_unit_restarts_always(name):
    text = unit(name)
    assert "Restart=always" in text.splitlines()
    assert f"ExecStart=/opt/actions-runner-{name}/run.sh" in text
    assert f"User={name}-runner" in text
    assert "NoNewPrivileges=true" in text


def test_runners_get_their_own_user_directory_and_service():
    names = defaults()["ci_vm_runners"]
    for key in (
        "github_runner_user",
        "github_runner_dir",
        "github_runner_service",
        "github_runner_name",
    ):
        values = [runner_vars(name)[key] for name in names]
        assert len(set(values)) == len(names), key
    assert all(runner_vars(name)["github_runner_user"] != "root" for name in names)


def test_each_runner_flushes_its_handlers_before_the_next_one():
    steps = task_file("runner.yml")
    assert [next(k for k in s if k.startswith("ansible.")) for s in steps] == [
        "ansible.builtin.include_role",
        "ansible.builtin.meta",
    ]
    assert steps[1]["ansible.builtin.meta"] == "flush_handlers"


def test_ci_runners_carry_control_and_never_moonlight():
    values = runner_vars("control-pc")
    assert values["github_runner_labels"] == ["self-hosted", "linux", "control"]
    assert values["github_runner_required_label"] == "control"
    assert "moonlight" not in values["github_runner_labels"]
    assert values["github_runner_groups"] == ["docker"]
    (check,) = [t for t in task_file("main.yml") if "ansible.builtin.assert" in t]
    assert "'moonlight' not in ci_vm_runner_labels" in check["ansible.builtin.assert"]["that"]


def test_runner_role_asserts_the_required_label_and_keeps_moonlight_for_laptops():
    runner_defaults = yaml.safe_load((RUNNER_ROLE / "defaults" / "main.yml").read_text())
    assert runner_defaults["github_runner_required_label"] == "moonlight"
    (check,) = [
        t
        for t in yaml.safe_load((RUNNER_ROLE / "tasks" / "main.yml").read_text())
        if "ansible.builtin.assert" in t
    ]
    assert (
        "github_runner_required_label in github_runner_labels"
        in check["ansible.builtin.assert"]["that"]
    )


def test_docker_publishes_container_ports_on_loopback_only():
    daemon = json.loads((ROLE / "templates" / "daemon.json.j2").read_text())
    assert daemon == {"ip": "127.0.0.1"}
    (write,) = [t for t in task_file("docker.yml") if "ansible.builtin.template" in t]
    assert write["ansible.builtin.template"]["dest"] == "/etc/docker/daemon.json"
    assert write["notify"] == "Restart docker"


def test_uv_is_pinned_by_version_and_checksum():
    values = defaults()
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["ci_vm_uv_version"])
    assert re.fullmatch(r"[0-9a-f]{64}", values["ci_vm_uv_sha256"])
    (download,) = [t for t in task_file("uv.yml") if "ansible.builtin.get_url" in t]
    assert download["ansible.builtin.get_url"]["checksum"] == "sha256:{{ ci_vm_uv_sha256 }}"


def test_role_holds_no_runner_token():
    text = "".join(p.read_text() for p in ROLE.rglob("*") if p.is_file())
    assert "github_runner_token" not in text
    assert "vault" not in text
    assert not REGISTRATION_TOKEN.search(text)


def test_converge_script_installs_and_verifies_the_ci_vm_twice():
    script = (REPO / "scripts" / "ci" / "ansible-converge.sh").read_text()
    assert script.count("playbook tests/ci-vm-install.yml") == 2
    assert "playbook tests/ci-vm-verify.yml" in script
    assert "FAIL ci-vm second run is not idempotent" in script


def test_no_role_file_has_comments():
    for path in [*ROLE.rglob("*.yml"), ANSIBLE / "ci_vm.yml"]:
        assert not any(line.lstrip().startswith("#") for line in path.read_text().splitlines()), (
            path
        )


def test_feature_map_lists_the_ci_vm():
    assert "infra-ci-vm.md" in (REPO / "verify" / "features" / "README.md").read_text()
    assert (REPO / "verify" / "features" / "infra-ci-vm.md").is_file()
