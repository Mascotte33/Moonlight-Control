import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "infra/observability/grafana"
DASH = json.loads((ROOT / "dashboards/fleet.json").read_text())
TABLE = next(p for p in DASH["panels"] if p["type"] == "table")
ALERTS = next(p for p in DASH["panels"] if p["type"] == "alertlist")


def transformation(kind):
    return next(t for t in TABLE["transformations"] if t["id"] == kind)


def test_table_queries_are_instant_table_frames():
    for target in TABLE["targets"]:
        assert target["instant"] is True
        assert target["format"] == "table"


def test_join_is_outer_on_instance_so_a_down_agent_keeps_its_row():
    join = transformation("joinByField")
    assert join["id"] == "joinByField"
    assert join["options"] == {"byField": "instance", "mode": "outer"}


def test_every_displayed_value_column_has_a_query():
    refs = {t["refId"] for t in TABLE["targets"]}
    options = transformation("organize")["options"]
    for name in options["includeByName"]:
        match = re.fullmatch(r"Value #(\w+)", name)
        if match:
            assert match.group(1) in refs
    assert set(options["includeByName"]) == set(options["renameByName"])


def test_label_columns_match_the_metric_labels_of_the_agent_contract():
    options = transformation("organize")["options"]["includeByName"]
    assert {"status", "state", "instance"} <= set(options)
    text = json.dumps(TABLE["targets"])
    assert "mlc_bot_status" in text and "mlc_bot_state" in text


def test_alert_list_shows_failing_states_and_hides_normal():
    states = ALERTS["options"]["stateFilter"]
    assert states["firing"] and states["pending"] and states["noData"] and states["error"]
    assert not states["normal"]


def test_panel_ids_are_unique_and_dashboard_is_provisioned_read_only():
    ids = [p["id"] for p in DASH["panels"]]
    assert len(ids) == len(set(ids))
    assert DASH["uid"] == "mlc-fleet"
    assert "id" not in DASH or DASH["id"] is None


@pytest.mark.parametrize("path", sorted(p for p in ROOT.rglob("*") if p.is_file()))
def test_no_wildcard_bind_or_secret_in_files(path):
    text = path.read_text()
    assert "0.0." + "0.0" not in text
    assert not re.search(r"[0-9a-f]{32,}", text)


def test_datasource_url_names_a_compose_service_and_its_published_port_stays_loopback():
    import yaml

    compose = yaml.safe_load((ROOT.parent / "compose.yml").read_text())
    source = yaml.safe_load((ROOT / "provisioning/datasources/prometheus.yml").read_text())
    host, port = source["datasources"][0]["url"].removeprefix("http://").split(":")
    assert host in compose["services"]
    for service in compose["services"].values():
        for published in service.get("ports", []):
            assert published.startswith("127.0.0.1:")
    assert any(p.endswith(f":{port}") for p in compose["services"][host]["ports"])
    assert not any("grafana" in str(v) for v in compose["services"][host].get("volumes", []))
