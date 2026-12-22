from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from mlc.observability.repo_files import REPO

CLI_IMAGE = (
    "docker:28.5.1-cli@sha256:9190b0613792e658a7783cf14b2d5ace5941bb68ede7276922ea36ee457d76ad"
)
SOCKET = "/var/run/docker.sock"


def run_docker(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("docker") or "docker"
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            [exe, *args], env=env, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        return subprocess.CompletedProcess([exe, *args], 127, "", f"{exe}: {exc}")


def compose_prefix(work: Path, names: list[str]) -> list[str]:
    if run_docker("compose", "version").returncode == 0:
        return ["compose"]
    mounts = [f"{SOCKET}:{SOCKET}", f"{REPO}:{REPO}:ro", f"{work}:{work}:ro"]
    return [
        *("run", "--rm"),
        *(arg for mount in mounts for arg in ("-v", mount)),
        *(arg for name in names for arg in ("-e", name)),
        *(CLI_IMAGE, "docker", "compose"),
    ]
