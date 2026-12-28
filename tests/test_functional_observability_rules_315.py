from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
RULES = REPO / "infra" / "observability" / "rules"
CRITICAL = {
    "MlcAgentDown",
    "MlcBotError",
    "MlcSafetyTripped",
    "MlcLiveModeOn",
}


def rules() -> dict[str, dict]:
    groups = yaml.safe_load((RULES / "mlc.yml").read_text())["groups"]
    return {r["alert"]: r for g in groups for r in g["rules"]}


def test_live_mode_safety_error_and_agent_down_are_critical_and_others_warning():
    for name, rule in rules().items():
        expected = "critical" if name in CRITICAL else "warning"
        assert rule["labels"]["severity"] == expected, name


def test_live_mode_fires_without_delay_and_safety_within_a_minute():
    found = rules()
    assert found["MlcLiveModeOn"]["for"] in {"0m", "0s"}
    assert found["MlcSafetyTripped"]["for"] in {"30s", "15s", "1m"}


def test_firing_cases_expect_the_worker_as_host_label():
    tests = yaml.safe_load((RULES / "mlc.test.yml").read_text())["tests"]
    for test in tests:
        for case in test["alert_rule_test"]:
            for alert in case["exp_alerts"]:
                labels = alert["exp_labels"]
                assert labels["host"] == labels["worker"], case["alertname"]


def test_promtool_fails_when_a_rule_expression_is_mutated(tmp_path):
    for src in RULES.iterdir():
        (tmp_path / src.name).write_text(src.read_text())
    mutated = (tmp_path / "mlc.yml").read_text().replace("mlc_live_mode == 1", "mlc_live_mode == 0")
    assert mutated != (tmp_path / "mlc.yml").read_text()
    (tmp_path / "mlc.yml").write_text(mutated)
    tmp_path.chmod(0o755)
    for f in tmp_path.iterdir():
        f.chmod(0o644)
    run = subprocess.run(  # noqa: S603 - fixed argv, tmp_path only
        [  # noqa: S607 - docker is resolved from PATH in CI
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "promtool",
            "-v",
            f"{tmp_path}:/r:ro",
            "prom/prometheus",
            "test",
            "rules",
            "/r/mlc.test.yml",
        ],
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert run.returncode != 0
    assert "FAILED" in run.stdout + run.stderr


OBS = REPO / "infra" / "observability"


def referenced_paths(node) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith("_file") and isinstance(value, str):
                found.append(value)
            elif key in {"files", "rule_files"}:
                found.extend(value)
            else:
                found.extend(referenced_paths(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(referenced_paths(item))
    return found


def container_paths(service: dict) -> set[str]:
    paths = {str(v).split(":")[1] for v in service.get("volumes", [])}
    for secret in service.get("secrets", []):
        if isinstance(secret, str):
            paths.add(f"/run/secrets/{secret}")
        else:
            target = secret.get("target", secret["source"])
            paths.add(target if target.startswith("/") else f"/run/secrets/{target}")
    return paths


def test_every_file_prometheus_yml_reads_exists_in_the_compose_container():
    config = yaml.safe_load((OBS / "prometheus.yml").read_text())
    compose = yaml.safe_load((OBS / "compose.yml").read_text())
    available = container_paths(compose["services"]["prometheus"])
    paths = referenced_paths(config)
    assert any(p.startswith("/run/secrets/") for p in paths)
    for path in paths:
        assert any(path == a or path.startswith(a.rstrip("/") + "/") for a in available), path


def test_compose_prometheus_sends_alerts_to_the_compose_alertmanager():
    config = yaml.safe_load((OBS / "prometheus.yml").read_text())
    compose = yaml.safe_load((OBS / "compose.yml").read_text())
    targets = [
        t
        for am in config.get("alerting", {}).get("alertmanagers", [])
        for sc in am.get("static_configs", [])
        for t in sc.get("targets", [])
    ]
    assert "alertmanager:9093" in targets
    mounted = container_paths(compose["services"]["alertmanager"])
    assert "/etc/alertmanager/alertmanager.yml" in mounted


def test_compose_alertmanager_mounts_a_config_alertmanager_can_load():
    compose = yaml.safe_load((OBS / "compose.yml").read_text())
    sources = [
        str(v).split(":")[0]
        for v in compose["services"]["alertmanager"].get("volumes", [])
        if str(v).split(":")[1] == "/etc/alertmanager/alertmanager.yml"
    ]
    assert sources
    for source in sources:
        if not source.startswith("./"):
            continue
        config = yaml.safe_load((OBS / source).read_text())
        for receiver in config.get("receivers") or []:
            for hook in receiver.get("webhook_configs") or []:
                assert str(hook.get("url")).startswith("http"), (source, hook.get("url"))


def required_compose_variables() -> set[str]:
    text = (OBS / "compose.yml").read_text()
    return set(re.findall(r"\$\{([A-Z0-9_]+):?\?", text))


def mlc_verify_observability_source() -> str:
    source = (REPO / "verify" / "scripts" / "mlc-verify").read_text()
    start = source.index("\ndef observability(")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def test_mlc_verify_observability_sets_every_variable_compose_requires():
    required = required_compose_variables()
    assert "MLC_OBS_ALERTMANAGER_CONFIG" in required
    body = mlc_verify_observability_source()
    missing = sorted(v for v in required if f'"{v}"' not in body)
    assert not missing, missing


def test_stack_feature_doc_names_every_variable_compose_requires():
    doc = (REPO / "verify" / "features" / "observability-stack.md").read_text()
    missing = sorted(v for v in required_compose_variables() if v not in doc)
    assert not missing, missing


def test_mlc_verify_render_env_produces_a_config_alertmanager_can_load(tmp_path):
    import os
    import sys

    token = tmp_path / "hub_alert_secret"
    token.write_text("verify")
    out = tmp_path / "alertmanager.yml"
    env = {
        **os.environ,
        "MLC_HUB_URL": "http://127.0.0.1:8090",
        "MLC_ALERTMANAGER_HUB_SECRET_FILE": str(token),
    }
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            sys.executable,
            str(REPO / "scripts" / "observability" / "render-alertmanager.py"),
            "--out",
            out,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    config = yaml.safe_load(out.read_text())
    hooks = [hook for r in config["receivers"] for hook in r.get("webhook_configs") or []]
    assert hooks
    for hook in hooks:
        assert hook["url"] == "http://127.0.0.1:8090/api/alertmanager"
        assert hook["http_config"]["authorization"]["credentials_file"] == str(token)
    body = mlc_verify_observability_source()
    assert '"MLC_HUB_URL": "http://127.0.0.1:8090"' in body
    assert '(secret_dir / "alertmanager.yml").chmod(0o644)' in body
    assert body.index('"alertmanager.yml").chmod(0o644)') < body.index('"up", "-d"')
