import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from mlc.observability.alert_stack import AlertStack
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


def rendered_token_path(tmp_path) -> str:
    out = tmp_path / "alertmanager.yml"
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
    done = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(RENDER), "--out", str(out)],
        env={**env, "MLC_TELEGRAM_CHAT_ID": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load(out.read_text())
    paths = {
        tg["bot_token_file"]
        for receiver in config["receivers"]
        for tg in receiver.get("telegram_configs", [])
    }
    assert len(paths) == 1
    return paths.pop()


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_compose_refuses_to_start_without_the_telegram_token_file() -> None:
    env = example_env()
    env.pop("MLC_OBS_TELEGRAM_TOKEN_FILE")
    done = compose_config(env)
    assert done.returncode != 0
    assert "MLC_OBS_TELEGRAM_TOKEN_FILE" in done.stderr


@pytest.mark.skipif(not HAS_COMPOSE, reason="docker compose is not installed")
def test_interpolated_compose_mounts_the_token_where_the_rendered_config_reads_it(tmp_path) -> None:
    token = tmp_path / "telegram_bot_token"
    done = compose_config({**example_env(), "MLC_OBS_TELEGRAM_TOKEN_FILE": str(token)})
    assert done.returncode == 0, done.stderr
    config = yaml.safe_load(done.stdout)
    target = rendered_token_path(tmp_path)
    assert config["services"]["alertmanager"]["secrets"] == [
        {"source": "telegram_bot_token", "target": target}
    ]
    assert config["secrets"]["telegram_bot_token"]["file"] == str(token)
    for name, svc in config["services"].items():
        if name != "alertmanager":
            assert "telegram_bot_token" not in {s["source"] for s in svc.get("secrets") or []}
        mounts = svc.get("volumes") or []
        assert all(target != m.get("target") for m in mounts), name


def test_env_example_and_fault_sim_set_every_required_compose_var(tmp_path) -> None:
    stack = AlertStack(
        tmp_path, agent=(1, "t"), prometheus_port=2, alertmanager_port=3, telegram_port=4
    )
    required = required_vars()
    assert "MLC_OBS_TELEGRAM_TOKEN_FILE" in required
    assert required <= set(example_env())
    assert required <= set(stack.env)


def test_fault_sim_uses_the_compose_secret_not_its_own_token_mount(tmp_path) -> None:
    stack = AlertStack(
        tmp_path, agent=(1, "t"), prometheus_port=2, alertmanager_port=3, telegram_port=4
    )
    stack.prepare()
    text = (tmp_path / "compose.override.yml").read_text().replace("!reset ", "")
    alertmanager = yaml.safe_load(text)["services"]["alertmanager"]
    assert alertmanager["volumes"] == []
    assert "secrets" not in alertmanager
    token = tmp_path / "telegram_bot_token"
    assert stack.env["MLC_OBS_TELEGRAM_TOKEN_FILE"] == str(token)
    assert token.read_text() == "0:fault-sim"
    assert token.stat().st_mode & 0o004


def test_stack_how_to_tells_the_user_to_set_the_telegram_token_file() -> None:
    text = (FEATURES / "observability-stack.md").read_text()
    how_to = text.split("## How to get to it (user POV)", 1)[1].split("\n## ", 1)[0]
    assert "MLC_OBS_TELEGRAM_TOKEN_FILE" in how_to
    assert "the two `_FILE` paths" not in how_to
    assert "65534" in how_to
