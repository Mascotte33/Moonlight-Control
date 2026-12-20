# Prometheus alert rules

`infra/observability/rules/mlc.yml` holds one alert per condition the agent already alerts on
(`src/mlc/agent/alerts.py`), plus agent down and live mode. Prometheus loads it from
`/etc/prometheus/rules/mlc.yml`. Every alert has a `severity` label, a `host` label (the target's `worker`
label, which Alertmanager groups by) and a one-line `summary` naming the host.

## Sub-features

- `observability-rule-agent-down`: `MlcAgentDown` (critical), `up{job="mlc-agent"} == 0` for 1m.
- `observability-rule-status`: `MlcBotStale`, `MlcNoBot`, `MlcBotInvalid`, `MlcBotUnreadable` (warning), on
  `mlc_bot_status{status=...} == 1` for 1m.
- `observability-rule-bot-state`: `MlcBotError` (critical) and `MlcBotStopped` (warning), on
  `mlc_bot_state{state=...} == 1` for 1m.
- `observability-rule-safety`: `MlcSafetyTripped` (critical), any `mlc_safety_tripped == 1` for 30s; the
  summary names the rule.
- `observability-rule-live-mode`: `MlcLiveModeOn` (critical), `mlc_live_mode == 1`, fires at once.
- `observability-rule-parity`: `tests/test_observability_rules.py` fails when a status or bot state in
  `ALERT_STATUSES` / `ALERT_BOT_STATES` has no rule.

## How to get to it (user POV)

- Alerts show on `http://127.0.0.1:9090/alerts` and go to Telegram through Alertmanager (critical and warning). The compose file mounts `prometheus.yml`, `rules/` and `targets/` read-only. The `mlc_*` rules stay quiet until the agent serves `/metrics` (issue #312).
- Add an agent condition: add it to `alerts.py`, then a rule in `mlc.yml` and a case in `mlc.test.yml`.

## Driving it with mlc-verify

- `uv run python scripts/ci/prometheus-scrape-check.py --out <dir>` runs `promtool check config`,
  `promtool check rules` and `promtool test rules` in the pinned Prometheus image (CI job `observability`).
- `uv run pytest -q tests/test_observability_rules.py`.
- Each case in `mlc.test.yml` feeds a series per rule and asserts it is quiet before its `for`, firing after it,
  and quiet when healthy or when the condition clears early.

## Gotchas

- The `host` label is templated from `worker`; a target without a `worker` label gets an empty host.
- Add a new status or state to the rules and tests together, or the parity test fails.
