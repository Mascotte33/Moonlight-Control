import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest
import tailscale_lab_janitor
import tailscale_mirror

from mlc.agent.bind import allowed_bind_host

ANSIBLE = Path(__file__).resolve().parents[1]
TESTS = ANSIBLE / "tests"
PLAYBOOK_BIN = Path(sys.executable).parent / "ansible-playbook"
HEADSCALE_IMAGE = "headscale/headscale:0.26.1"
LAPTOP_DOCKERFILE = TESTS / "laptop.Dockerfile"
LAPTOP_IMAGE = f"mlc-laptop-test:{hashlib.sha256(LAPTOP_DOCKERFILE.read_bytes()).hexdigest()[:12]}"
LAB_CA = "/usr/local/share/ca-certificates/mlc-tailscale-lab.crt"
AGENT_TOKEN = "fedcba9876543210" * 4


def sh(*args: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, check=check, timeout=timeout)  # noqa: S603


class Lab:
    def __init__(self, workdir: Path):
        tag = uuid.uuid4().hex[:8]
        self.network = f"mlc-ts-{tag}"
        self.headscale = f"mlc-headscale-{tag}"
        self.laptop = f"mlc-laptop-{tag}"
        self.mirror = f"mlc-ts-mirror-{tag}"
        self.workdir = workdir

    def start(self) -> None:
        tailscale_lab_janitor.remove_stale_labs(sh)
        sh(
            "docker",
            "build",
            "-q",
            "--network",
            "host",
            "-t",
            LAPTOP_IMAGE,
            "-f",
            str(LAPTOP_DOCKERFILE),
            str(TESTS),
            timeout=600,
        )
        for octet in random.sample([o for o in range(16, 250) if o != 77], 20):
            created = sh(
                "docker",
                "network",
                "create",
                "--subnet",
                f"172.30.{octet}.0/24",
                self.network,
                check=False,
            )
            if created.returncode == 0:
                break
        else:
            raise RuntimeError(created.stderr)
        self.headscale_ip = f"172.30.{octet}.10"
        config = self.workdir / "headscale.yaml"
        config.write_text(
            (TESTS / "headscale.yaml").read_text().replace("172.30.77.10", self.headscale_ip)
        )
        sh(
            "docker",
            "run",
            "-d",
            "--name",
            self.headscale,
            "--network",
            self.network,
            "--ip",
            self.headscale_ip,
            "-v",
            f"{config}:/etc/headscale/config.yaml:ro",
            HEADSCALE_IMAGE,
            "serve",
        )
        tls = self.workdir / "tls"
        self.start_mirror(f"172.30.{octet}.30", tls)
        sh(
            "docker",
            "run",
            "-d",
            "--name",
            self.laptop,
            "--hostname",
            "laptop-01",
            "--network",
            self.network,
            "--ip",
            f"172.30.{octet}.20",
            "--dns",
            "127.0.0.1",
            "--add-host",
            f"{tailscale_mirror.HOSTNAME}:{self.mirror_ip}",
            "--privileged",
            "--cgroupns=host",
            "-v",
            "/sys/fs/cgroup:/sys/fs/cgroup:rw",
            LAPTOP_IMAGE,
        )
        sh("docker", "cp", str(tls / "ca.crt"), f"{self.laptop}:{LAB_CA}")
        self.wait_for(lambda: "listening and serving HTTP" in self.logs(self.headscale))
        self.wait_for(
            lambda: (
                self.on_laptop("systemctl", "is-system-running").stdout.strip()
                in {"running", "degraded"}
            )
        )
        self.wait_for(
            lambda: (
                self.on_laptop(
                    "python3",
                    "-c",
                    f"import socket; socket.create_connection(('{self.headscale_ip}', 8080), 3)",
                ).returncode
                == 0
            ),
            failure=f"laptop cannot reach headscale on {self.network}; docker lost bridge rules",
        )
        self.on_laptop("update-ca-certificates", check=True)
        self.wait_for(self.mirror_answers, explain=self.mirror_problem)
        self.headscale_cli("users", "create", "moonlight")

    def start_mirror(self, ip: str, tls: Path) -> None:
        self.mirror_ip = ip
        root = self.workdir / "mirror"
        tailscale_mirror.fill(root, "noble")
        tailscale_mirror.certificates(tls)
        sh(
            "docker",
            "create",
            "--name",
            self.mirror,
            "--network",
            self.network,
            "--ip",
            ip,
            "--entrypoint",
            "python3",
            LAPTOP_IMAGE,
            "-I",
            "/serve.py",
            ip,
            "/srv",
            "/tls/server.crt",
            "/tls/server.key",
        )
        sh("docker", "cp", f"{root}/.", f"{self.mirror}:/srv")
        sh("docker", "cp", f"{tls}/.", f"{self.mirror}:/tls")
        sh("docker", "cp", str(TESTS / "tailscale_mirror_serve.py"), f"{self.mirror}:/serve.py")
        sh("docker", "start", self.mirror)

    def probe_mirror(self) -> subprocess.CompletedProcess:
        url = f"https://{tailscale_mirror.HOSTNAME}/{tailscale_mirror.SUITE}/dists/noble/InRelease"
        probe = f"import urllib.request; urllib.request.urlopen('{url}', timeout=5)"
        return self.on_laptop("python3", "-c", probe)

    def mirror_answers(self) -> bool:
        return self.probe_mirror().returncode == 0

    def mirror_problem(self) -> str:
        state_format = "{{.State.Status}} exit={{.State.ExitCode}} error={{.State.Error}}"
        state = sh("docker", "inspect", "-f", state_format, self.mirror, check=False)
        return (
            "the repository mirror did not answer"
            f"\n--- probe from the laptop ---\n{self.probe_mirror().stderr[-2000:]}"
            f"\n--- mirror container ---\n{state.stdout}{state.stderr}"
            f"\n--- mirror log ---\n{self.logs(self.mirror)[-4000:]}"
        )

    def stop(self) -> None:
        sh("docker", "rm", "-f", self.laptop, self.headscale, self.mirror, check=False)
        sh("docker", "network", "rm", self.network, check=False)

    def logs(self, name: str) -> str:
        result = sh("docker", "logs", name, check=False)
        return result.stdout + result.stderr

    def diagnostics(self) -> str:
        journal = self.on_laptop("journalctl", "-u", "tailscaled", "--no-pager", "-n", "80")
        return (
            f"\n--- tailscaled journal ---\n{journal.stdout}"
            f"\n--- headscale log ---\n{self.logs(self.headscale)[-4000:]}"
        )

    def wait_for(
        self, ready, seconds: float = 60, failure: str = "lab not ready", explain=None
    ) -> None:
        deadline = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > deadline:
                raise TimeoutError(explain() if explain else failure)
            time.sleep(0.5)

    def headscale_cli(self, *args: str) -> dict:
        out = sh("docker", "exec", self.headscale, "headscale", *args, "-o", "json").stdout
        return json.loads(out)

    def auth_key(self, *tags: str) -> str:
        args = ["preauthkeys", "create", "-u", "1", "-e", "1h"]
        if tags:
            args += ["--tags", ",".join(tags)]
        return self.headscale_cli(*args)["key"]

    def on_laptop(self, *args: str, check: bool = False) -> subprocess.CompletedProcess:
        return sh("docker", "exec", self.laptop, *args, check=check)

    def play(self, **extra) -> subprocess.CompletedProcess:
        inventory = self.workdir / "inventory.yml"
        inventory.write_text(
            json.dumps(
                {
                    "laptops": {
                        "hosts": {
                            "laptop-01": {
                                "ansible_connection": "community.docker.docker",
                                "ansible_host": self.laptop,
                            }
                        }
                    }
                }
            )
        )
        extra_vars = self.workdir / "extra.json"
        extra_vars.write_text(
            json.dumps(
                {
                    "tailscale_login_server": f"http://{self.headscale_ip}:8080",
                    "tailscale_agent_token": AGENT_TOKEN,
                    **extra,
                }
            )
        )
        tree = self.workdir / "ansible"
        if not tree.exists():
            shutil.copytree(ANSIBLE, tree, ignore=shutil.ignore_patterns("vault.yml", "tests"))
        return subprocess.run(  # noqa: S603
            [str(PLAYBOOK_BIN), "-i", str(inventory), "-e", f"@{extra_vars}", "tailscale.yml"],
            cwd=tree,
            capture_output=True,
            text=True,
            timeout=300,
            env={**os.environ, "ANSIBLE_FORCE_COLOR": "0", "ANSIBLE_NOCOLOR": "1"},
        )


def recap(result: subprocess.CompletedProcess) -> dict[str, int]:
    match = re.search(r"laptop-01\s*:\s*(.*)", result.stdout.split("PLAY RECAP")[-1])
    assert match, result.stdout + result.stderr
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", match.group(1))}


def tailscale_self(lab: Lab) -> dict:
    return json.loads(lab.on_laptop("tailscale", "status", "--json", check=True).stdout)["Self"]


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    lab = Lab(tmp_path_factory.mktemp("tailscale-role"))
    try:
        lab.start()
        yield lab
    finally:
        lab.stop()


def test_first_install_rides_out_a_30_second_repository_outage(lab):
    sh("docker", "pause", lab.mirror)
    resume = threading.Timer(30, sh, ("docker", "unpause", lab.mirror), {"check": False})
    resume.start()
    try:
        result = lab.play()
    finally:
        resume.cancel()
        resume.join()
        sh("docker", "unpause", lab.mirror, check=False)
    assert tailscale_mirror.HOSTNAME in lab.on_laptop("getent", "hosts", lab.mirror_ip).stdout
    retrying = "FAILED - RETRYING: [laptop-01]: tailscale : Install the pinned Tailscale apt"
    assert retrying in result.stdout, result.stdout + result.stderr
    assert "put a tagged auth key in vault_tailscale_authkey" in result.stdout, (
        result.stdout + result.stderr
    )
    assert lab.on_laptop("tailscale", "version").returncode == 0


def test_an_unresponsive_tailscaled_stops_the_role_with_a_clear_message(lab):
    shim = "/usr/local/bin/tailscale"
    lab.on_laptop(
        "sh",
        "-c",
        f"printf '#!/bin/sh\\necho failed to connect to local tailscaled >&2\\nexit 1\\n' > {shim}"
        f" && chmod 755 {shim}",
        check=True,
    )
    try:
        result = lab.play(tailscale_authkey=lab.auth_key("tag:moonlight"))
    finally:
        lab.on_laptop("rm", "-f", shim, check=True)
    assert result.returncode != 0
    assert "tailscaled is not responding" in result.stdout
    assert "failed to connect to local tailscaled" in result.stdout
    assert "from_json" not in result.stdout


def test_without_a_vault_key_the_role_stops_before_joining(lab):
    result = lab.play()
    assert result.returncode != 0
    assert "put a tagged auth key in vault_tailscale_authkey" in result.stdout
    state = json.loads(lab.on_laptop("tailscale", "status", "--json").stdout)["BackendState"]
    assert state != "Running"


def test_an_untagged_key_is_refused_because_its_node_key_would_expire(lab):
    key = lab.auth_key()
    result = lab.play(tailscale_authkey=key, tailscale_tags=[])
    assert result.returncode != 0
    assert "untagged nodes get a key that expires" in result.stdout
    assert key not in result.stdout + result.stderr


def reset_tailscaled(lab: Lab) -> None:
    lab.on_laptop(
        "sh",
        "-c",
        "systemctl stop tailscaled && rm -f /var/lib/tailscale/tailscaled.state"
        " && systemctl start tailscaled",
        check=True,
    )


def test_a_node_joined_without_the_tag_fails_the_key_expiry_check(lab):
    key = lab.auth_key()
    reset_tailscaled(lab)
    up = lab.on_laptop(
        "tailscale",
        "up",
        f"--auth-key={key}",
        f"--login-server=http://{lab.headscale_ip}:8080",
        "--hostname=laptop-01",
        "--timeout=60s",
    )
    assert up.returncode == 0, up.stdout + up.stderr + lab.diagnostics()
    result = lab.play()
    assert result.returncode != 0
    assert "Node key expiry is not disabled" in result.stdout
    reset_tailscaled(lab)


def test_first_run_joins_tagged_without_key_expiry_and_binds_the_agent(lab):
    key = lab.auth_key("tag:moonlight")
    result = lab.play(tailscale_authkey=key)
    assert result.returncode == 0, result.stdout + result.stderr + lab.diagnostics()
    assert recap(result)["changed"] > 0
    assert key not in result.stdout + result.stderr

    node = tailscale_self(lab)
    assert "KeyExpiry" not in node
    assert node["Tags"] == ["tag:moonlight"]

    ip = lab.on_laptop("tailscale", "ip", "-4", check=True).stdout.strip()
    env = lab.on_laptop("cat", "/etc/moonlight-control/agent.env", check=True).stdout
    assert env == f"MLC_BIND={ip}\nMLC_TOKEN={AGENT_TOKEN}\n"
    mode = lab.on_laptop("stat", "-c", "%a %U %G", "/etc/moonlight-control/agent.env", check=True)
    assert mode.stdout.split() == ["600", "root", "root"]
    assert AGENT_TOKEN not in result.stdout + result.stderr
    assert allowed_bind_host(ip) == ip
    assert lab.on_laptop("sh", "-c", "ls /tmp/*.tskey").returncode != 0


def test_second_run_changes_nothing(lab):
    result = lab.play(tailscale_authkey=lab.auth_key("tag:moonlight"))
    assert result.returncode == 0, result.stdout + result.stderr + lab.diagnostics()
    assert recap(result)["changed"] == 0
    assert recap(result)["failed"] == 0


def test_rerun_without_the_vault_key_is_fine_once_joined(lab):
    result = lab.play()
    assert result.returncode == 0, result.stdout + result.stderr + lab.diagnostics()
    assert recap(result)["changed"] == 0
