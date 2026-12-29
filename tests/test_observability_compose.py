from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
import yaml

from mlc.agent.bind import BindAddressError, allowed_bind_host

STACK = Path(__file__).resolve().parents[1] / "infra" / "observability"
COMPOSE = STACK / "compose.yml"
ENV_EXAMPLE = STACK / ".env.example"
PINNED_IMAGE = re.compile(
    r"^[a-z0-9][a-z0-9./_-]*:(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]*)@sha256:[0-9a-f]{64}$"
)
SECRET_NAME = re.compile(r"PASSWORD|PASSWD|TOKEN|SECRET|API_?KEY|CREDENTIAL", re.IGNORECASE)
SECRET_ARG = re.compile(r"(password|passwd|token|secret|api[_-]?key)\s*[=:]\s*\S", re.IGNORECASE)
URL_CREDENTIALS = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
FILE_REFERENCE = re.compile(r"^\$\{[A-Z0-9_]+(:?\?[^}]*)?\}$")
ADMIN_FLAGS = (
    "--web.enable-admin-api",
    "--web.enable-lifecycle",
    "--web.enable-remote-write-receiver",
)


def port_host(entry: object) -> str | None:
    if isinstance(entry, dict):
        return entry.get("host_ip")
    text = str(entry).split("/")[0]
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        return host if rest.count(":") == 2 else None
    parts = text.split(":")
    return parts[0] if len(parts) == 3 else None


def port_violations(name: str, service: dict) -> list[str]:
    found = []
    for entry in service.get("ports") or []:
        host = port_host(entry)
        if host is None:
            found.append(f"{name}: port {entry!r} has no host address")
            continue
        try:
            allowed_bind_host(host)
        except BindAddressError:
            found.append(f"{name}: port {entry!r} binds {host!r}, not 127.0.0.1 or a Tailscale IP")
    return found


def environment_items(service: dict) -> list[tuple[str, str]]:
    env = service.get("environment") or {}
    if isinstance(env, dict):
        return [(str(k), "" if v is None else str(v)) for k, v in env.items()]
    return [(item.partition("=")[0], item.partition("=")[2]) for item in map(str, env)]


def secret_violations(name: str, service: dict) -> list[str]:
    found = []
    for key, value in environment_items(service):
        if not SECRET_NAME.search(key) or not value:
            continue
        if not key.endswith("_FILE"):
            found.append(
                f"{name}: {key} holds a literal secret; use {key}__FILE and a compose secret"
            )
        elif not value.startswith("/run/secrets/"):
            found.append(f"{name}: {key} must point into /run/secrets/, got {value!r}")
    return found


def strings(node: object) -> list[str]:
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in strings(k) + strings(v)]
    if isinstance(node, list):
        return [s for item in node for s in strings(item)]
    return [str(node)] if isinstance(node, str) else []


def literal_secret_strings(compose: dict) -> list[str]:
    return [
        f"value {text!r} carries a secret"
        for text in strings(compose)
        if SECRET_ARG.search(text) or URL_CREDENTIALS.search(text)
    ]


def argv(value: object) -> list[str]:
    if isinstance(value, str):
        return shlex.split(value)
    return [str(item) for item in value or []]


def violations(compose: dict) -> list[str]:
    found = literal_secret_strings(compose)
    for name, service in (compose.get("services") or {}).items():
        if not isinstance(service, dict):
            found.append(f"{name}: service is not a mapping")
            continue
        found += port_violations(name, service)
        if str(service.get("network_mode", "")).startswith("host"):
            found.append(f"{name}: network_mode host")
        image = str(service.get("image", ""))
        match = PINNED_IMAGE.match(image)
        if not match or match["tag"] == "latest":
            found.append(
                f"{name}: image {image!r} is not pinned to a version tag and sha256 digest"
            )
        found += secret_violations(name, service)
        args = argv(service.get("entrypoint")) + argv(service.get("command"))
        found += [
            f"{name}: {flag} enabled" for flag in ADMIN_FLAGS if any(flag in arg for arg in args)
        ]
    for name, secret in (compose.get("secrets") or {}).items():
        source = str((secret or {}).get("file", ""))
        if not FILE_REFERENCE.match(source):
            found.append(f"{name}: secret file {source!r} must be an env var path outside the repo")
    return found


def load() -> dict:
    return yaml.safe_load(COMPOSE.read_text())


def service(**overrides: object) -> dict:
    base = {
        "image": "prom/prometheus:v3.5.0@sha256:" + "a" * 64,
        "ports": ["127.0.0.1:9090:9090"],
    }
    return {"services": {"svc": {**base, **overrides}}}


def test_observability_compose_has_no_violations() -> None:
    assert violations(load()) == []


def test_stack_runs_prometheus_alertmanager_and_grafana_with_named_volumes() -> None:
    compose = load()
    assert set(compose["services"]) == {"prometheus", "alertmanager", "grafana", "hub-relay"}
    named = set(compose["volumes"])
    for svc in compose["services"].values():
        assert svc["volumes"]
        for volume in svc["volumes"]:
            parts = str(volume).split(":")
            if parts[0] in named:
                continue
            source_ok = parts[0].startswith("./") or FILE_REFERENCE.match(parts[0])
            assert source_ok and parts[-1] == "ro", volume


@pytest.mark.parametrize(
    "port",
    [
        "0.0.0.0:9090:9090",
        "9090:9090",
        "9090",
        9090,
        "[::]:9090:9090",
        "192.168.1.10:9090:9090",
        "${MLC_OBS_BIND}:9090:9090",
        "localhost:9090:9090",
        {"target": 9090, "published": 9090},
        {"target": 9090, "published": 9090, "host_ip": "0.0.0.0"},  # noqa: S104 - the refused bind under test
    ],
)
def test_check_fails_on_port_without_loopback_or_tailscale_host(port: object) -> None:
    assert violations(service(ports=[port]))


@pytest.mark.parametrize(
    "port",
    [
        "127.0.0.1:9090:9090",
        "100.101.102.103:9090:9090",
        "[fd7a:115c:a1e0::1]:9090:9090",
        "127.0.0.1:9090:9090/tcp",
        {"target": 9090, "published": 9090, "host_ip": "100.64.0.1"},
    ],
)
def test_check_accepts_loopback_and_tailscale_hosts(port: object) -> None:
    assert violations(service(ports=[port])) == []


def test_check_fails_on_host_networking() -> None:
    assert violations(service(network_mode="host"))


@pytest.mark.parametrize(
    "image",
    [
        "prom/prometheus",
        "prom/prometheus:latest",
        "prom/prometheus:v3.5.0",
        "prom/prometheus:latest@sha256:" + "a" * 64,
        "prom/prometheus@sha256:" + "a" * 64,
        "",
    ],
)
def test_check_fails_on_unpinned_image(image: str) -> None:
    assert violations(service(image=image))


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment": {"GF_SECURITY_ADMIN_PASSWORD": "hunter2"}},
        {"environment": ["GF_SECURITY_ADMIN_PASSWORD=hunter2"]},
        {"environment": {"MLC_TOKEN": "abc123"}},
        {"environment": {"AGENT_SECRET": "abc123"}},
        {"environment": {"GF_SECURITY_ADMIN_PASSWORD__FILE": "/etc/grafana/pw"}},
        {"command": ["--web.config.password=hunter2"]},
        {"command": "prometheus --bearer-token=abc"},
        {"entrypoint": ["/bin/sh", "-c", "grafana --password=hunter2"]},
        {"labels": {"note": "token: abc123"}},
        {"healthcheck": {"test": ["CMD", "wget", "http://u:x@h/?api_key=abc"]}},
        {"x-extra": "secret=abc123"},
        {"healthcheck": {"test": ["CMD", "wget", "http://admin:hunter2@127.0.0.1:3000/"]}},
        {"labels": {"url": "https://mlc:s3cr3t@grafana:3000/"}},
    ],
)
def test_check_fails_on_literal_password_or_token(overrides: dict) -> None:
    assert violations(service(**overrides))


@pytest.mark.parametrize("bad", [None, "prometheus", ["127.0.0.1:9090:9090"]])
def test_check_reports_a_malformed_service_and_still_checks_the_others(bad: object) -> None:
    compose = service(ports=["0.0.0.0:9090:9090"])
    compose["services"]["broken"] = bad
    found = violations(compose)
    assert "broken: service is not a mapping" in found
    assert any(item.startswith("svc: port") for item in found)


@pytest.mark.parametrize("source", ["./grafana_admin_password", "/home/mlc/pw", ""])
def test_check_fails_on_secret_file_not_taken_from_an_env_var(source: str) -> None:
    compose = service()
    compose["secrets"] = {"pw": {"file": source}}
    assert violations(compose)


@pytest.mark.parametrize("flag", ADMIN_FLAGS)
@pytest.mark.parametrize(
    "where",
    [
        lambda flag: {"command": ["--config.file=/etc/prometheus/prometheus.yml", flag]},
        lambda flag: {"command": f"--config.file=/etc/prometheus/prometheus.yml {flag}"},
        lambda flag: {"entrypoint": ["/bin/prometheus", flag]},
        lambda flag: {"entrypoint": f"/bin/sh -c '/bin/prometheus {flag}'"},
    ],
)
def test_check_fails_on_prometheus_admin_flags(flag: str, where) -> None:
    assert violations(service(**where(flag)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"command": "--config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/prometheus"},
        {"healthcheck": {"test": ["CMD", "wget", "-qO-", "http://127.0.0.1:9090/-/healthy"]}},
    ],
)
def test_check_accepts_string_command_and_url_without_credentials(overrides: dict) -> None:
    assert violations(service(**overrides)) == []


def test_grafana_anonymous_access_and_sign_up_are_off() -> None:
    env = dict(environment_items(load()["services"]["grafana"]))
    assert env["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert env["GF_USERS_ALLOW_SIGN_UP"] == "false"
    assert env["GF_SECURITY_ADMIN_PASSWORD__FILE"] == "/run/secrets/grafana_admin_password"  # noqa: S105 - a path, not a secret


def test_grafana_password_and_agent_token_are_mounted_secrets() -> None:
    compose = load()
    assert "grafana_admin_password" in compose["services"]["grafana"]["secrets"]
    assert "agent_token" in compose["services"]["prometheus"]["secrets"]
    assert set(compose["secrets"]) == {
        "grafana_admin_password",
        "agent_token",
        "hub_alert_secret",
    }


def test_alertmanager_gets_the_hub_secret_where_its_config_reads_it() -> None:
    compose = load()
    template = yaml.safe_load((STACK / "alertmanager.yml").read_text())
    paths = {
        hook["http_config"]["authorization"]["credentials_file"]
        for receiver in template["receivers"]
        for hook in receiver.get("webhook_configs", [])
    }
    assert len(paths) == 1
    assert compose["services"]["alertmanager"]["secrets"] == [
        paths.pop().removeprefix("/run/secrets/")
    ]
    source = compose["secrets"]["hub_alert_secret"]["file"]
    assert source.startswith("${MLC_OBS_HUB_ALERT_SECRET_FILE:?")


def test_env_example_names_secret_paths_outside_the_repo() -> None:
    pairs = [
        line.split("=", 1)
        for line in ENV_EXAMPLE.read_text().splitlines()
        if line and not line.startswith("#")
    ]
    for key, value in pairs:
        if SECRET_NAME.search(key):
            assert key.endswith("_FILE"), key
            assert value.startswith("/") and not Path(value).is_relative_to(STACK.parents[1]), value
    assert {k for k, _ in pairs} >= {
        "MLC_OBS_GRAFANA_PASSWORD_FILE",
        "MLC_OBS_AGENT_TOKEN_FILE",
        "MLC_OBS_HUB_ALERT_SECRET_FILE",
    }


def test_ci_runs_compose_config_with_example_env_and_this_check() -> None:
    workflow = yaml.safe_load((STACK.parents[1] / ".github" / "workflows" / "ci.yml").read_text())
    job = workflow["jobs"]["observability-compose"]
    steps = [str(step.get("run", "")) for step in job["steps"]]
    assert any(
        "docker compose --env-file .env.example config -q" in run
        and "infra/observability" in run
        and re.search(r"docker:[\w.-]+@sha256:[0-9a-f]{64}", run)
        for run in steps
    )
    suite = [str(step.get("run", "")) for step in workflow["jobs"]["python-tests"]["steps"]]
    assert "uv run pytest -q -n auto --dist worksteal" in suite
