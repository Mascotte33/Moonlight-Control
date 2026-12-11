import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
BIN = Path(sys.executable).parent
INVENTORY = "tests/base-inventory.yml"
CONTAINER = f"mlc-ansible-target-{uuid.uuid4().hex[:8]}"
IMAGE = "mlc-ansible-target:24.04"
CONTINUE_ON_FAILURE_KEYS = {"ignore_errors", "ignore_unreachable", "max_fail_percentage"}


def site_playbooks():
    for entry in yaml.safe_load((ANSIBLE / "site.yml").read_text()):
        yield from yaml.safe_load((ANSIBLE / entry["ansible.builtin.import_playbook"]).read_text())


def ansible_playbook(*args):
    return subprocess.run(  # noqa: S603 - fixed argv built from repo paths
        [str(BIN / "ansible-playbook"), "-i", INVENTORY, *args],
        cwd=ANSIBLE,
        env={**os.environ, "ANSIBLE_NOCOLOR": "1", "MLC_ANSIBLE_TARGET": CONTAINER},
        capture_output=True,
        text=True,
        check=False,
    )


def listed_plays():
    result = ansible_playbook("site.yml", "--list-hosts", "--list-tasks")
    assert result.returncode == 0, result.stderr
    plays = []
    for line in result.stdout.splitlines():
        header = re.match(r"\s+play #\d+ \((.+)\): (.+?)\tTAGS", line)
        if header:
            plays.append({"pattern": header.group(1), "hosts": [], "tasks": []})
            continue
        task = re.match(r"\s+(\w+) : (.+?)\tTAGS", line)
        if task and plays:
            plays[-1]["tasks"].append((task.group(1), task.group(2)))
            continue
        host = re.match(r"\s{6}(\S+)$", line)
        if host and plays and not plays[-1]["tasks"]:
            plays[-1]["hosts"].append(host.group(1))
    return plays


def test_site_runs_base_then_arduino_udev_then_tailscale_then_github_runner_then_wol_roles():
    roles = [play["tasks"][0][0] for play in listed_plays()]
    assert roles == ["base", "arduino_udev", "tailscale", "github_runner", "wol"]


def test_every_site_play_resolves_to_the_laptops_group_and_its_hosts():
    for play in listed_plays():
        assert play["pattern"] == "laptops"
        assert play["hosts"] == ["mint-sim"]


def test_base_preflight_is_the_first_thing_site_runs():
    tasks = [task for play in listed_plays() for task in play["tasks"]]
    first_change = tasks.index(("base", "Ensure LightDM is installed"))
    preflight = tasks[:first_change]
    assert all(name.startswith(("Require", "Look up")) for _, name in preflight)
    assert {role for role, _ in preflight} == {"base"}


def test_every_site_play_becomes_root():
    for play in site_playbooks():
        assert play["become"] is True


def test_no_site_play_or_base_task_lets_a_failed_host_continue():
    for play in site_playbooks():
        assert not CONTINUE_ON_FAILURE_KEYS & play.keys()
    for task_file in (ANSIBLE / "roles" / "base" / "tasks").glob("*.yml"):
        for task in yaml.safe_load(task_file.read_text()) or []:
            assert not CONTINUE_ON_FAILURE_KEYS & task.keys(), task_file.name


docker_only = pytest.mark.skipif(
    os.environ.get("MLC_DOCKER_TESTS") != "1" or shutil.which("docker") is None,
    reason="needs a privileged Docker container; set MLC_DOCKER_TESTS=1 where Docker is available",
)


def docker(*args):
    return subprocess.run(  # noqa: S603 - fixed argv, docker found on PATH
        ["docker", *args],  # noqa: S607 - docker is resolved from PATH on purpose
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def fresh_machine():
    context = ANSIBLE / "tests"
    built = docker("build", "-q", "-t", IMAGE, "-f", str(context / "base.Dockerfile"), str(context))
    assert built.returncode == 0, built.stderr
    started = docker(
        "run", "-d", "--name", CONTAINER, "--privileged", "--cgroupns=host",
        "-v", "/sys/fs/cgroup:/sys/fs/cgroup:rw", "--tmpfs", "/run", "--tmpfs", "/run/lock", IMAGE,
    )  # fmt: skip
    assert started.returncode == 0, started.stderr
    docker("exec", CONTAINER, "systemctl", "is-system-running", "--wait")
    yield
    docker("rm", "-f", CONTAINER)


@docker_only
def test_site_refused_by_base_preflight_changes_nothing_on_the_machine(fresh_machine):
    result = ansible_playbook("site.yml", "-e", "base_autologin_user=root")
    assert result.returncode != 0
    assert re.search(r"mint-sim +: ok=\d+ +changed=0 .*failed=1", result.stdout)
    assert "TASK [arduino_udev" not in result.stdout
    assert "TASK [tailscale" not in result.stdout
    assert "TASK [wol" not in result.stdout
    for path in (
        "/etc/lightdm/lightdm.conf.d/99-mlc-base.conf",
        "/etc/udev/rules.d/70-moonlight-arduino.rules",
        "/usr/share/keyrings/tailscale-archive-keyring.gpg",
        "/etc/systemd/system/mlc-wol@.service",
    ):
        assert docker("exec", CONTAINER, "test", "-e", path).returncode != 0, path


@docker_only
def test_base_and_arduino_udev_together_are_idempotent_and_keep_base_verified(fresh_machine):
    for playbook in ("base.yml", "arduino_udev.yml"):
        assert ansible_playbook(playbook).returncode == 0
    for playbook in ("base.yml", "arduino_udev.yml"):
        second = ansible_playbook(playbook)
        assert second.returncode == 0, second.stdout
        assert re.search(r"mint-sim +: ok=\d+ +changed=0 .*failed=0", second.stdout), second.stdout
    verify = ansible_playbook("tests/base-verify.yml")
    assert re.search(r"mint-sim +: ok=\d+ +changed=0 .*failed=0", verify.stdout), verify.stdout
    modemmanager = docker("exec", CONTAINER, "systemctl", "is-enabled", "ModemManager.service")
    assert modemmanager.stdout.strip() == "masked"
