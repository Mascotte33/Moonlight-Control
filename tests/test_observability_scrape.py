from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path

import pytest
import yaml

from mlc.agent.bind import LOOPBACK, TAILSCALE_NETWORKS

REPO = Path(__file__).resolve().parents[1]
OBS = REPO / "infra" / "observability"
CONFIG = OBS / "prometheus.yml"
TARGETS = OBS / "targets" / "agents.json"
CI = REPO / ".github" / "workflows" / "ci.yml"
TARGETS_IN_CONTAINER = "/etc/prometheus/targets/agents.json"
LABEL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


class TargetError(ValueError):
    pass


def split_target(target: str) -> tuple[str, int]:
    match = re.fullmatch(r"\[([0-9a-fA-F:]+)\]:(\d+)|([^:\[\]]+):(\d+)", target)
    if not match:
        raise TargetError(f"{target!r} is not host:port")
    host = match.group(1) or match.group(3)
    port = int(match.group(2) or match.group(4))
    if not 1 <= port <= 65535:
        raise TargetError(f"{target!r} has port {port} outside 1-65535")
    return host, port


def check_target(target: str) -> None:
    host, _ = split_target(target)
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise TargetError(f"{target!r}: host must be an IP literal") from exc
    if address == LOOPBACK or any(address in net for net in TAILSCALE_NETWORKS):
        return
    raise TargetError(f"{target!r}: only 127.0.0.1 or a Tailscale IP")


def check_targets_file(entries: object) -> None:
    if not isinstance(entries, list) or not entries:
        raise TargetError("agents.json must be a non-empty list of target groups")
    for group in entries:
        if not isinstance(group, dict) or set(group) - {"targets", "labels"}:
            raise TargetError(f"bad target group {group!r}")
        targets = group.get("targets")
        if not isinstance(targets, list) or not targets:
            raise TargetError(f"group {group!r} has no targets")
        for target in targets:
            if not isinstance(target, str):
                raise TargetError(f"target {target!r} is not a string")
            check_target(target)
        labels = group.get("labels", {})
        if not isinstance(labels, dict):
            raise TargetError(f"labels {labels!r} is not an object")
        for name, value in labels.items():
            if not LABEL_NAME.match(name) or name.startswith("__") or not isinstance(value, str):
                raise TargetError(f"bad label {name!r}={value!r}")


def config() -> dict:
    return yaml.safe_load(CONFIG.read_text())


def agent_job() -> dict:
    jobs = config()["scrape_configs"]
    assert [job["job_name"] for job in jobs] == ["mlc-agent"]
    return jobs[0]


def test_one_agent_job_scrapes_metrics_every_15_seconds():
    job = agent_job()
    assert job["metrics_path"] == "/metrics"
    assert job["scheme"] == "http"
    assert job["scrape_interval"] == "15s"
    assert config()["global"]["scrape_interval"] == "15s"


def test_targets_come_only_from_the_agents_json_file():
    job = agent_job()
    assert "static_configs" not in job
    assert [sd["files"] for sd in job["file_sd_configs"]] == [[TARGETS_IN_CONTAINER]]
    sd_keys = {key for key in job if key.endswith("_sd_configs")}
    assert sd_keys == {"file_sd_configs"}


def test_token_is_read_from_a_credentials_file_outside_the_repo():
    job = agent_job()
    auth = job["authorization"]
    assert auth.get("type", "Bearer") == "Bearer"
    assert set(auth) <= {"type", "credentials_file"}
    path = auth["credentials_file"]
    assert path.startswith("/run/secrets/")
    assert not path.startswith("/etc/prometheus/")
    assert not (OBS / Path(path).name).exists()
    for forbidden in ("bearer_token", "bearer_token_file", "basic_auth", "credentials:"):
        assert forbidden not in CONFIG.read_text()


def test_no_token_like_value_under_observability():
    files = sorted(p for p in OBS.rglob("*") if p.is_file())
    assert [p.relative_to(OBS).as_posix() for p in files] == [
        ".env.example",
        "alertmanager.yml",
        "compose.yml",
        "grafana/dashboards/fleet.json",
        "grafana/provisioning/dashboards/dashboards.yml",
        "grafana/provisioning/datasources/prometheus.yml",
        "prometheus.yml",
        "rules/mlc.test.yml",
        "rules/mlc.yml",
        "targets/agents.json",
    ]
    for path in files:
        text = re.sub(r"@sha256:[0-9a-f]{64}\b|\b[A-Z][A-Z0-9_]*__FILE\b", "", path.read_text())
        assert not re.search(r"[A-Za-z0-9_\-]{32,}", text), path


def test_repo_agents_json_lists_only_loopback_or_tailscale_targets():
    entries = json.loads(TARGETS.read_text())
    check_targets_file(entries)
    hosts = [split_target(t)[0] for group in entries for t in group["targets"]]
    assert any(ipaddress.ip_address(h) in TAILSCALE_NETWORKS[0] for h in hosts)
    assert all(split_target(t)[1] == 8787 for group in entries for t in group["targets"])


@pytest.mark.parametrize(
    "target",
    [
        "127.0.0.1:8787",
        "100.64.0.10:8787",
        "100.127.255.254:8787",
        "[fd7a:115c:a1e0::1]:8787",
    ],
)
def test_loopback_and_tailscale_targets_are_accepted(target):
    check_targets_file([{"targets": [target]}])


@pytest.mark.parametrize(
    "target",
    [
        "0.0.0.0:8787",
        "192.168.1.20:8787",
        "10.0.0.5:8787",
        "100.63.255.255:8787",
        "100.128.0.1:8787",
        "127.0.0.2:8787",
        "8.8.8.8:8787",
        "[::1]:8787",
        "[::]:8787",
        "[fd7a:115c:a1e1::1]:8787",
        "worker-1:8787",
        "worker-1.tailnet.ts.net:8787",
        "localhost:8787",
        "100.64.0.10",
        "100.64.0.10:0",
        "100.64.0.10:70000",
        "http://100.64.0.10:8787",
    ],
)
def test_target_outside_loopback_and_tailscale_is_rejected(target):
    with pytest.raises(TargetError):
        check_targets_file([{"targets": [target]}])


def test_one_bad_target_after_good_ones_rejects_the_file():
    entries = json.loads(TARGETS.read_text())
    entries.append({"targets": ["100.64.0.11:8787", "100.64.0.12:8787"], "labels": {"worker": "b"}})
    entries.append(
        {"targets": ["100.64.0.13:8787", "192.168.1.20:8787"], "labels": {"worker": "c"}}
    )
    with pytest.raises(TargetError, match="192.168.1.20"):
        check_targets_file(entries)


@pytest.mark.parametrize(
    "entries",
    [
        [],
        {},
        [{"targets": []}],
        [{"targets": "100.64.0.10:8787"}],
        [{"targets": [8787]}],
        [{"labels": {"worker": "a"}}],
        [{"targets": ["100.64.0.10:8787"], "labels": {"__address__": "0.0.0.0:8787"}}],
        [{"targets": ["100.64.0.10:8787"], "labels": {"worker": 1}}],
        [{"targets": ["100.64.0.10:8787"], "url": "http://0.0.0.0:8787"}],
    ],
)
def test_malformed_targets_file_is_rejected(entries):
    with pytest.raises(TargetError):
        check_targets_file(entries)


def test_adding_a_worker_is_one_entry_in_agents_json():
    entries = json.loads(TARGETS.read_text())
    entries.append({"targets": ["100.64.0.11:8787"], "labels": {"worker": "worker-2"}})
    check_targets_file(entries)
    assert "file_sd_configs" in agent_job()


def test_ci_runs_promtool_and_the_file_sd_check_in_a_pinned_prometheus_image():
    jobs = yaml.safe_load(CI.read_text())["jobs"]
    job = jobs["observability"]
    assert job["if"] == "github.event_name == 'pull_request' && !github.event.pull_request.draft"
    runs = " ".join(step.get("run", "") for step in job["steps"])
    assert "scripts/ci/prometheus-scrape-check.py" in runs
    script = (REPO / "scripts" / "ci" / "prometheus-scrape-check.py").read_text()
    assert re.search(r"prom/prometheus:v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", script)
    assert re.search(r'"promtool",\s*IMAGE,\s*"check",\s*"config"', script)
