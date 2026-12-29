import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from mlc.observability.alert_stack import AlertStack
from mlc.observability.hub_process import HubProcess
from mlc.observability.repo_files import RENDER, REPO, STACK

COMPOSE = STACK / "compose.yml"
FEATURES = REPO / "verify" / "features"
DOCKER = shutil.which("docker")
HAS_COMPOSE = DOCKER is not None and (
    subprocess.run([DOCKER, "compose", "version"], capture_output=True, check=False).returncode == 0  # noqa: S603 - fixed argv
)


def example_env() -> dict[str, str]:
    lines = (STACK / ".env.example").read_text().split()
    return dict(line.split("=", 1) for line in lines)


def compose_config(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MLC_OBS_")}
    return subprocess.run(  # noqa: S603 - fixed argv
        [str(DOCKER), "compose", "-f", str(COMPOSE), "config", "--format", "json"],
        env={**clean, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def required_vars() -> set[str]:
    return set(re.findall(r"\$\{(MLC_OBS_\w+):\?", COMPOSE.read_text()))


def rendered_secret_path(tmp_path) -> str:
    out = tmp_path / "alertmanager.yml"
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(RENDER), "--out", str(out)],
        env={**env, "MLC_HUB_URL": "http://hub-relay:8788"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load(out.read_text())
    paths = {
        webhook["http_config"]["authorization"]["credentials_file"]
        for receiver in config["receivers"]
        for webhook in receiver.get("webhook_configs", [])
    }
    assert len(paths) == 1
    return paths.pop()


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_compose_refuses_to_start_without_the_hub_secret_file() -> None:
    env = example_env()
    env.pop("MLC_OBS_HUB_ALERT_SECRET_FILE")
    done = compose_config(env)
    assert done.returncode != 0
    assert "MLC_OBS_HUB_ALERT_SECRET_FILE" in done.stderr


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_interpolated_compose_mounts_the_secret_where_the_config_reads_it(tmp_path) -> None:
    secret = tmp_path / "hub_alert_secret"
    done = compose_config({**example_env(), "MLC_OBS_HUB_ALERT_SECRET_FILE": str(secret)})
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load(done.stdout)
    target = rendered_secret_path(tmp_path)
    assert config["services"]["alertmanager"]["secrets"] == [
        {"source": "hub_alert_secret", "target": target}
    ]
    assert config["secrets"]["hub_alert_secret"]["file"] == str(secret)
    for name, svc in config["services"].items():
        if name != "alertmanager":
            assert "hub_alert_secret" not in {s["source"] for s in svc.get("secrets") or []}
        mounts = svc.get("volumes") or []
        assert all(target != m.get("target") for m in mounts), name


def test_env_example_and_fault_sim_set_every_required_compose_var(tmp_path) -> None:
    stack = AlertStack(tmp_path, agent=(1, "t"), prometheus_port=2, alertmanager_port=3, hub_port=4)
    required = required_vars()
    assert "MLC_OBS_HUB_ALERT_SECRET_FILE" in required
    assert required <= set(example_env())
    assert required <= set(stack.env)


def test_fault_sim_uses_the_compose_secret_not_its_own_mount(tmp_path) -> None:
    stack = AlertStack(tmp_path, agent=(1, "t"), prometheus_port=2, alertmanager_port=3, hub_port=4)
    stack.prepare()
    text = (tmp_path / "compose.override.yml").read_text().replace("!reset ", "")
    alertmanager = yaml.safe_load(text)["services"]["alertmanager"]
    assert alertmanager["volumes"] == []
    assert "secrets" not in alertmanager
    secret = tmp_path / "hub_alert_secret"
    assert stack.env["MLC_OBS_HUB_ALERT_SECRET_FILE"] == str(secret)
    HubProcess(tmp_path, 4, agent=(1, "t"), push_origin="http://127.0.0.1:5")._files()
    assert secret.read_text()
    assert secret.stat().st_mode & 0o004


def test_stack_how_to_tells_the_user_to_set_the_hub_secret_file() -> None:
    text = (FEATURES / "observability-stack.md").read_text()
    how_to = text.split("## How to get to it (user POV)", 1)[1].split("\n## ", 1)[0]
    assert "MLC_OBS_HUB_ALERT_SECRET_FILE" in how_to
    assert "the two `_FILE` paths" not in how_to
    assert "65534" in how_to


def stack_how_to() -> str:
    text = (FEATURES / "observability-stack.md").read_text()
    return text.split("## How to get to it (user POV)", 1)[1].split("\n## ", 1)[0]


def test_stack_how_to_names_every_compose_var_without_a_default() -> None:
    no_default = set(re.findall(r"\$\{(MLC_OBS_\w+):?\?", COMPOSE.read_text()))
    assert no_default >= required_vars() | {"MLC_OBS_ALERTMANAGER_CONFIG"}
    how_to = stack_how_to()
    assert {name for name in no_default if f"`{name}`" not in how_to} == set()
    assert set(example_env()) >= no_default


def read_secret_in_alertmanager(tmp_path, mode: int) -> subprocess.CompletedProcess[str]:
    image = yaml.safe_load(COMPOSE.read_text())["services"]["alertmanager"]["image"]
    for name in ("grafana", "agent"):
        (tmp_path / name).write_text("x")
    config = tmp_path / "am.yml"
    config.write_text("route: {receiver: r}\nreceivers: [{name: r}]\n")
    secret = tmp_path / "hub"
    secret.write_text("howto")
    owned = subprocess.run(  # noqa: S603 - fixed argv
        [
            str(DOCKER),
            "run",
            "--rm",
            "--user",
            "0",
            "--entrypoint",
            "sh",
            "-v",
            f"{tmp_path}:/d",
            image,
            "-c",
            f"chown 0:65534 /d/hub && chmod {mode:o} /d/hub",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    assert owned.returncode == 0, owned.stderr
    env = {
        "MLC_OBS_GRAFANA_PASSWORD_FILE": str(tmp_path / "grafana"),
        "MLC_OBS_AGENT_TOKEN_FILE": str(tmp_path / "agent"),
        "MLC_OBS_ALERTMANAGER_CONFIG": str(config),
        "MLC_OBS_HUB_ALERT_SECRET_FILE": str(secret),
        "MLC_OBS_HUB_SOCKET_DIR": str(tmp_path / "socket"),
    }
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MLC_OBS_")}
    project = f"ft355{mode:o}"
    try:
        return subprocess.run(  # noqa: S603 - fixed argv
            [
                str(DOCKER),
                "compose",
                "-p",
                project,
                "-f",
                str(COMPOSE),
                "run",
                "--rm",
                "--no-deps",
                "--entrypoint",
                "cat",
                "alertmanager",
                "/run/secrets/hub_alert_secret",
            ],
            env={**clean, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
    finally:
        subprocess.run(  # noqa: S603 - fixed argv
            [str(DOCKER), "compose", "-p", project, "-f", str(COMPOSE), "down", "-v"],
            env={**clean, **env},
            capture_output=True,
            check=False,
            timeout=60,
        )


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_how_to_secret_mode_is_readable_by_alertmanager(tmp_path) -> None:
    assert "`sudo chgrp 65534` and `chmod 640` on the hub alert secret" in " ".join(
        stack_how_to().split()
    )
    done = read_secret_in_alertmanager(tmp_path, 0o640)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "howto"


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_owner_only_secret_is_not_readable_by_alertmanager(tmp_path) -> None:
    done = read_secret_in_alertmanager(tmp_path, 0o600)
    assert done.returncode != 0
    assert "Permission denied" in done.stderr
