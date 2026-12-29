from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import yaml

from mlc.observability.compose_cli import compose_prefix, run_docker
from mlc.observability.errors import FaultSimError
from mlc.observability.repo_files import RENDER, STACK

HOST_LABEL = "fault-sim"
SERVICES = ("prometheus", "alertmanager")
GROUP_S = "1s"
DOWN_ATTEMPTS = 3
ALERT_SECRET = "hub_alert_secret"  # noqa: S105 - name of a file, not a secret
SECRET_MOUNT = f"/run/secrets/{ALERT_SECRET}"


class AlertStack:
    def __init__(
        self,
        work: Path,
        *,
        agent: tuple[int, str],
        prometheus_port: int,
        alertmanager_port: int,
        hub_port: int,
    ) -> None:
        self.work = work
        self.agent_port, self.agent_token = agent
        self.ports = {"prometheus": prometheus_port, "alertmanager": alertmanager_port}
        self.hub_port = hub_port
        self.project = f"mlc-fault-sim-{secrets.token_hex(4)}"
        self.env = {
            "MLC_OBS_GRAFANA_PASSWORD_FILE": str(work / "grafana_admin_password"),
            "MLC_OBS_AGENT_TOKEN_FILE": str(work / "agent_token"),
            "MLC_OBS_ALERTMANAGER_CONFIG": str(work / "alertmanager.yml"),
            "MLC_OBS_TELEGRAM_TOKEN_FILE": str(work / "telegram_bot_token"),
        }
        self.prefix: list[str] = []

    def _write(self, name: str, text: str) -> None:
        path = self.work / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        path.chmod(0o644)

    def _render_alertmanager(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
        env["MLC_TELEGRAM_CHAT_ID"] = "1"
        out = self.work / "alertmanager.yml"
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, str(RENDER), "--out", str(out)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode:
            raise FaultSimError(f"alertmanager config not rendered: {done.stderr.strip()}")
        config = yaml.safe_load(out.read_text())
        config["route"] |= {"group_wait": GROUP_S, "group_interval": GROUP_S}
        config["receivers"] = [
            {"name": r["name"], "webhook_configs": [self._hub_webhook()]} if len(r) > 1 else r
            for r in config["receivers"]
        ]
        self._write("alertmanager.yml", yaml.safe_dump(config, sort_keys=False, width=1000))

    def _hub_webhook(self) -> dict:
        return {
            "url": f"http://127.0.0.1:{self.hub_port}/api/alertmanager",
            "send_resolved": True,
            "http_config": {"authorization": {"credentials_file": SECRET_MOUNT}},
        }

    def _prometheus_config(self) -> str:
        config = yaml.safe_load((STACK / "prometheus.yml").read_text())
        target = f"127.0.0.1:{self.ports['alertmanager']}"
        config["alerting"]["alertmanagers"] = [{"static_configs": [{"targets": [target]}]}]
        return yaml.safe_dump(config, sort_keys=False)

    def _override(self) -> str:
        base = yaml.safe_load((STACK / "compose.yml").read_text())["services"]
        extra = {
            "prometheus": [
                f"{self.work}/prometheus.yml:/etc/prometheus/prometheus.yml:ro",
                f"{self.work}/targets:/etc/prometheus/targets:ro",
            ],
            "alertmanager": [f"{self.work}/{ALERT_SECRET}:{SECRET_MOUNT}:ro"],
        }
        services = {
            name: {
                "network_mode": "host",
                "ports": "RESET",
                "restart": "no",
                "command": [
                    *base[name]["command"],
                    f"--web.listen-address=127.0.0.1:{self.ports[name]}",
                ],
                "volumes": extra[name],
            }
            for name in SERVICES
        }
        text = yaml.safe_dump({"services": services}, sort_keys=False, width=1000)
        return text.replace("ports: RESET", "ports: !reset []")

    def prepare(self) -> None:
        self._write("grafana_admin_password", secrets.token_urlsafe(18))
        self._write("agent_token", self.agent_token)
        self._write("telegram_bot_token", "0:fault-sim")
        target = {
            "targets": [f"127.0.0.1:{self.agent_port}"],
            "labels": {"worker": HOST_LABEL},
        }
        self._write("targets/agents.json", json.dumps([target]))
        (self.work / "targets").chmod(0o755)
        self._write("prometheus.yml", self._prometheus_config())
        self._render_alertmanager()
        self._write("compose.override.yml", self._override())

    def compose(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.prefix = self.prefix or compose_prefix(self.work, list(self.env))
        files = ("-f", str(STACK / "compose.yml"), "-f", str(self.work / "compose.override.yml"))
        return run_docker(
            *self.prefix, "-p", self.project, *files, *args, env={**os.environ, **self.env}
        )

    def start(self) -> None:
        self.prepare()
        done = self.compose("up", "-d", *SERVICES)
        if done.returncode:
            raise FaultSimError(f"compose up failed: {done.stderr.strip()}")

    def logs(self) -> str:
        done = self.compose("logs", "--no-color")
        return done.stdout + done.stderr

    def leftovers(self) -> list[str]:
        label = f"label=com.docker.compose.project={self.project}"
        found = []
        for kind, argv in (
            ("container", ("ps", "-aq")),
            ("volume", ("volume", "ls", "-q")),
            ("network", ("network", "ls", "-q")),
        ):
            done = run_docker(*argv, "--filter", label)
            if done.returncode:
                raise FaultSimError(f"cannot list {kind}s: {done.stderr.strip()}")
            found += [f"{kind} {item}" for item in done.stdout.split()]
        return found

    def stop(self) -> None:
        if not (self.work / "compose.override.yml").exists():
            return
        for _ in range(DOWN_ATTEMPTS):
            done = self.compose("down", "-v", "--remove-orphans", "-t", "5")
            left = self.leftovers()
            if done.returncode == 0 and not left:
                return
        raise FaultSimError(f"teardown left {left or 'nothing'}: {done.stderr.strip()}")
