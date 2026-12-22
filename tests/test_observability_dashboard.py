import json
import re
from pathlib import Path

import yaml

from mlc.agent.metrics import FAMILIES

ROOT = Path(__file__).resolve().parents[1] / "infra/observability/grafana"
DASHBOARD = ROOT / "dashboards/fleet.json"
ALLOWED = {"up"} | {name for name, _ in FAMILIES}
FUNCTIONS = {"sum", "by", "without", "max", "min", "avg", "count", "job", "instance"}


def load():
    return json.loads(DASHBOARD.read_text())


def exprs(dash):
    return [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]


def idents(expr):
    stripped = re.sub(r'"[^"]*"', '""', expr)
    return set(re.findall(r"[A-Za-z_:][A-Za-z0-9_:]*", stripped))


def test_dashboard_is_valid_json_with_panels():
    dash = load()
    assert dash["uid"] == "mlc-fleet"
    assert dash["panels"]


def test_every_query_uses_an_agent_metric_or_up():
    queries = exprs(load())
    assert queries
    for expr in queries:
        used = idents(expr) - FUNCTIONS
        assert used and used <= ALLOWED, expr
    covered = set().union(*(idents(e) for e in queries))
    assert ALLOWED <= covered


def test_no_hard_coded_host():
    text = DASHBOARD.read_text()
    assert not re.search(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", text)
    assert "localhost" not in text
    for expr in exprs(load()):
        assert "instance=" not in expr.replace(" ", "")
        assert "instance=~" not in expr.replace(" ", "")


def test_table_has_every_fleet_column_and_alert_list_exists():
    dash = load()
    kinds = {p["type"] for p in dash["panels"]}
    assert kinds == {"table", "alertlist"}
    table = next(p for p in dash["panels"] if p["type"] == "table")
    organize = next(t for t in table["transformations"] if t["id"] == "organize")
    renamed = set(organize["options"]["renameByName"].values())
    assert {
        "Host",
        "Bot status",
        "Bot state",
        "Live mode",
        "State age (s)",
        "Safety trips",
    } <= renamed


def test_panels_use_the_provisioned_datasource_uid():
    source = yaml.safe_load((ROOT / "provisioning/datasources/prometheus.yml").read_text())
    ds = source["datasources"][0]
    assert ds["type"] == "prometheus"
    assert ds["url"] == "http://prometheus:9090"
    for panel in load()["panels"]:
        if panel["type"] == "table":
            assert panel["datasource"]["uid"] == ds["uid"]
            for target in panel["targets"]:
                assert target["datasource"]["uid"] == ds["uid"]


def test_provider_points_at_a_path_and_no_plugins_or_secrets():
    provider = yaml.safe_load((ROOT / "provisioning/dashboards/dashboards.yml").read_text())
    assert provider["providers"][0]["type"] == "file"
    assert provider["providers"][0]["options"]["path"]
    for path in ROOT.rglob("*"):
        if path.is_file():
            text = path.read_text().lower()
            assert "password" not in text
            assert "token" not in text
            assert "http://" not in text.replace("http://prometheus:9090", "")
            assert "https://" not in text
    for panel in load()["panels"]:
        assert panel["type"] in {"table", "alertlist"}


def test_compose_mounts_provisioning_and_dashboards_read_only_outside_the_data_volume():
    compose = yaml.safe_load((ROOT.parent / "compose.yml").read_text())
    mounts = {}
    for entry in compose["services"]["grafana"]["volumes"]:
        source, target, *mode = entry.split(":")
        mounts[target] = (source, mode)
    provider = yaml.safe_load((ROOT / "provisioning/dashboards/dashboards.yml").read_text())
    path = provider["providers"][0]["options"]["path"]
    for target, local in (("/etc/grafana/provisioning", "provisioning"), (path, "dashboards")):
        source, mode = mounts[target]
        assert (ROOT.parent / source).resolve() == (ROOT / local).resolve()
        assert mode == ["ro"]
    volumes = [t for t, (s, _) in mounts.items() if s in compose.get("volumes", {})]
    for target in volumes:
        assert not path.startswith(target.rstrip("/") + "/")
