# Observability dashboard

Grafana loads one dashboard, `Moonlight fleet`, and a Prometheus data source from files under
`infra/observability/grafana`. The dashboard has a per-host table (agent up, bot status, bot state, live mode, state age,
safety trips) and an alert list. Every query uses `up` or an `mlc_*` metric from the agent `/metrics` endpoint, never a host name or address.

## Sub-features

- `dashboard-datasource`: data source `Prometheus` (uid `prometheus`) at `http://prometheus:9090` on the compose network.
- `dashboard-provider`: compose mounts `infra/observability/grafana/provisioning` and `infra/observability/grafana/dashboards` read-only under `/etc/grafana`, outside the `grafana-data` volume; a file provider loads `/etc/grafana/dashboards`; the dashboard is read-only in the UI.
- `dashboard-fleet-table`: one row per `instance`, joined from `up`, `mlc_bot_status`, `mlc_bot_state`, `mlc_live_mode`, `mlc_state_age_seconds` and `sum by (instance) (mlc_safety_tripped)`.
- `dashboard-alert-list`: built-in alert list panel showing firing, pending, no-data and error alerts.
- `dashboard-no-hardcode`: no host, IP, plugin, external URL or secret appears in the files.

## How to get to it (user POV)

- Open Grafana on 127.0.0.1:3000 (observability compose stack), dashboard `Moonlight fleet`.

## Driving it with mlc-verify

Preconditions: none; this is static configuration, checked without Grafana.

- `uv run pytest -q tests/test_observability_dashboard.py` passes (valid JSON, allowed metrics only, no host, data source uid matches).
- `python3 -c "import json;json.load(open('infra/observability/grafana/dashboards/fleet.json'))"` exits 0.
- Once #312 lands: `mlc-verify launch hunt`, then scrape the agent `/metrics` and grep it for every metric name in `fleet.json`.

## Gotchas

- Loading in the compose stack is checked by the fault-simulation issue, not here.
- The names come from the agent metrics issue (#312); renaming one there needs the same change in `fleet.json`.
