from __future__ import annotations

import re
from pathlib import Path

import yaml

from mlc.agent.metrics import BOT_STATES, STATUSES

REPO = Path(__file__).resolve().parents[1]
RULES = REPO / "infra" / "observability" / "rules"
PROMETHEUS = REPO / "infra" / "observability" / "prometheus.yml"
SCRAPE_CHECK = REPO / "scripts" / "ci" / "prometheus-scrape-check.py"


def load_rules() -> dict[str, dict]:
    groups = yaml.safe_load((RULES / "mlc.yml").read_text())["groups"]
    return {rule["alert"]: rule for group in groups for rule in group["rules"]}


def test_every_alert_status_has_a_rule_on_that_status():
    rules = load_rules()
    covered = {
        m.group(1)
        for rule in rules.values()
        for m in re.finditer(r'mlc_bot_status\{status="(\w+)"\}\s*==\s*1', rule["expr"])
    }
    assert covered == set(STATUSES) - {"ok"}


def test_every_alert_bot_state_has_a_rule_on_that_state():
    rules = load_rules()
    covered = {
        m.group(1)
        for rule in rules.values()
        for m in re.finditer(r'mlc_bot_state\{state="(\w+)"\}\s*==\s*1', rule["expr"])
    }
    assert covered == set(BOT_STATES) - {"starting", "running", "paused", "stopping"}


def test_safety_agent_down_and_live_mode_rules_exist():
    rules = load_rules()
    assert rules["MlcSafetyTripped"]["expr"].replace(" ", "") == "mlc_safety_tripped==1"
    assert rules["MlcAgentDown"]["expr"].replace(" ", "") == 'up{job="mlc-agent"}==0'
    assert rules["MlcAgentDown"]["for"] == "1m"
    assert rules["MlcLiveModeOn"]["expr"].replace(" ", "") == "mlc_live_mode==1"
    assert rules["MlcLiveModeOn"]["labels"]["severity"] == "critical"


def test_every_rule_has_severity_and_a_one_line_summary_with_the_host():
    for name, rule in load_rules().items():
        assert rule["labels"]["severity"] in {"critical", "warning"}, name
        assert rule["labels"]["host"], name
        summary = rule["annotations"]["summary"]
        assert "\n" not in summary.strip(), name
        assert "$labels.worker" in summary, name


def test_every_rule_has_firing_not_yet_and_healthy_cases_in_the_promtool_file():
    rules = load_rules()
    tests = yaml.safe_load((RULES / "mlc.test.yml").read_text())["tests"]
    for name, rule in rules.items():
        cases = [t for t in tests if all(a["alertname"] == name for a in t["alert_rule_test"])]
        firing = [a for t in cases for a in t["alert_rule_test"] if a["exp_alerts"]]
        quiet = [a for t in cases for a in t["alert_rule_test"] if not a["exp_alerts"]]
        assert firing and quiet, name
        assert any(a["exp_alerts"][0]["exp_labels"]["severity"] for a in firing), name
        if rule["for"] not in {"0m", "0s"}:
            assert len(cases) >= 3, name
    assert {a["alertname"] for t in tests for a in t["alert_rule_test"]} == set(rules)


def test_prometheus_loads_the_rules_and_ci_script_tests_them():
    assert "/etc/prometheus/rules/mlc.yml" in yaml.safe_load(PROMETHEUS.read_text())["rule_files"]
    script = SCRAPE_CHECK.read_text()
    assert '"check", "rules"' in script
    assert '"test", "rules"' in script


def test_compose_mounts_every_path_prometheus_yml_references():
    config = yaml.safe_load(PROMETHEUS.read_text())
    compose = yaml.safe_load((REPO / "infra" / "observability" / "compose.yml").read_text())
    mounts = [
        v.split(":") for v in compose["services"]["prometheus"]["volumes"] if v.startswith("./")
    ]
    dests = {m[1]: m[0] for m in mounts}
    assert dests["/etc/prometheus/prometheus.yml"] == "./prometheus.yml"
    referenced = list(config["rule_files"])
    for job in config["scrape_configs"]:
        for sd in job.get("file_sd_configs", []):
            referenced.extend(sd["files"])
    assert referenced
    for path in referenced:
        assert any(path.startswith(dest.rstrip("/") + "/") for dest in dests), path
    for src in dests.values():
        assert (REPO / "infra" / "observability" / src).exists(), src
