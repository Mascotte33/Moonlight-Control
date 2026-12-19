# Agent metrics

The agent exposes its view of the bot to Prometheus on `GET /metrics`, in the text exposition format
(`text/plain; version=0.0.4`), behind the same bearer token as `/state`. Values come from the same bounded
state read as `/health` and `/state`; the endpoint never sends a command to the bot and never touches the
input path. The names are fixed because the alert rules and the Grafana fleet dashboard use them.

## Sub-features

- `metrics-auth`: 401 without `Authorization: Bearer <MLC_TOKEN>` or with a wrong token; `/metrics/` is 401 too.
- `metrics-status`: `mlc_bot_status{status}` is 1 for the current status and 0 for the others, always all five
  of `ok`, `stale`, `no_bot`, `invalid`, `unreadable`.
- `metrics-state`: `mlc_bot_state{state}` is 1 for the state in the snapshot and 0 for the other contract states
  (`starting`, `running`, `paused`, `stopping`, `stopped`, `error`).
- `metrics-safety`: one `mlc_safety_tripped{name}` series with value 1 per tripped safety rule; none when nothing
  is tripped.
- `metrics-live-mode`: `mlc_live_mode` is 1 only when the snapshot says `live_mode: true`, else 0.
- `metrics-age`: `mlc_state_age_seconds` is the time since the snapshot `ts` (0 for a `ts` in the future).
- `metrics-no-snapshot`: for `no_bot`, `invalid` and `unreadable` only the `mlc_bot_status` series are sent;
  every family still has its `# HELP` and `# TYPE` lines. `unreadable` answers within about 1 s.

## How to get to it (user POV)

- Prometheus scrapes every agent's `/metrics` every 15 s with the token from a mounted file
  ([Prometheus agent scrape](./observability-scrape.md)).
- By hand: `curl -H "Authorization: Bearer $MLC_TOKEN" http://<tailscale-ip>:8787/metrics`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `P` is `port` and `T` the `token` file from
  `/tmp/mlc-verify/current`. `mlc-verify http` parses JSON only, so capture with
  `curl -s -D $E/<name>.headers -H "Authorization: Bearer $T" 127.0.0.1:$P/metrics > $E/<name>.txt`
  where `E` is `.verify-evidence/<run_id>`.

- **Auth.** `curl -s -o /dev/null -w '%{http_code}' 127.0.0.1:$P/metrics` prints `401`.
- **Ok.** Capture `metrics-ok`: `content-type: text/plain; version=0.0.4; charset=utf-8`,
  `mlc_bot_status{status="ok"} 1`, `mlc_bot_state{state="running"} 1`, `mlc_live_mode 0`, age below 1 s.
- **Stale.** `kill -STOP` the `bot` pid and its children (`pgrep -P`), wait 6 s, capture `metrics-stale`:
  `mlc_bot_status{status="stale"} 1`, the last state stays, age above 5 s.
- **Unreadable, no bot, invalid.** With the bot still stopped: replace `state.json` in the run directory with a
  FIFO and capture `metrics-unreadable` (about 1 s); `rm state.json` and capture `metrics-no-bot`; write
  `{"schema_version":1}` and capture `metrics-invalid`. Each has only its status at 1 and no state, safety,
  live mode or age samples.
- **Tripped safety.** Write back a saved snapshot with a future `ts`, `bot.state` `paused` and
  `safety.tripped` `["hp_critical","player_nearby"]`; capture `metrics-tripped`: one
  `mlc_safety_tripped{name=...} 1` per rule and `mlc_bot_state{state="paused"} 1`. `kill -CONT` the pids;
  the next capture is `ok` again.
- **Real Prometheus.** `uv run python scripts/ci/prometheus-scrape-check.py --agent 127.0.0.1:$P --token-file
  <run dir>/token --out $E/observability-scrape`: the added target is `health: up` with an empty `lastError`.
- `mlc-verify cleanup` afterwards. Tests: `uv run pytest -q tests/test_agent_metrics.py` (strict exposition
  parser, every status, tripped safety, bot error, no command sent).

## Gotchas

- `stale` keeps the last state and safety series; alerts on `mlc_bot_state` should also check the status.
- Absent `mlc_live_mode` means no readable snapshot, not live mode off.
- The `bot` pid in `run.json` is the `uv` wrapper; stopping only it leaves the bot publishing.
