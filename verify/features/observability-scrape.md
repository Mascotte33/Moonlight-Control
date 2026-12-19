# Prometheus agent scrape

`infra/observability/prometheus.yml` has one scrape job, `mlc-agent`, that reads every agent's `/metrics` each
15 s. Targets come from `targets/agents.json` (file service discovery), so adding a worker is one entry there and
Prometheus picks it up without a reload. The agent token is read from `/run/secrets/mlc-agent-token`, a file
mounted from outside the repo. The `up` series per target is the agent-down signal.

## Sub-features

- `observability-scrape-job`: one job `mlc-agent`, path `/metrics`, scheme `http`, interval 15 s, bearer token
  from `authorization.credentials_file`; no inline token, `bearer_token` or `static_configs`.
- `observability-file-sd`: targets only from `/etc/prometheus/targets/agents.json`; a new entry is scraped
  within about 30 s while the config load time stays the same.
- `observability-target-policy`: every target is `<ip>:<port>` with 127.0.0.1 or a Tailscale IP
  (100.64.0.0/10, fd7a:115c:a1e0::/48), the same ranges as the agent bind. Hostnames, LAN, public, `::1`,
  wildcard and other loopback addresses are refused by `tests/test_observability_scrape.py`.
- `observability-agent-down`: `up{job="mlc-agent"} == 0` for a target means the agent did not answer or
  refused the token.

## How to get to it (user POV)

- Add a worker: append `{"targets": ["<tailscale ip>:8787"], "labels": {"worker": "<name>"}}` to
  `infra/observability/targets/agents.json` on the Prometheus host. No restart or reload.
- Run Prometheus with the config at `/etc/prometheus/prometheus.yml`, the targets directory at
  `/etc/prometheus/targets` and the agent token (same as the agents' `MLC_TOKEN`) at
  `/run/secrets/mlc-agent-token`, listening on 127.0.0.1 or the Tailscale IP:
  `docker run --network host -v <repo>/infra/observability/prometheus.yml:/etc/prometheus/prometheus.yml:ro
  -v <targets dir>:/etc/prometheus/targets:ro -v <token file>:/run/secrets/mlc-agent-token:ro
  prom/prometheus:v3.5.0 --config.file=/etc/prometheus/prometheus.yml
  --web.listen-address=127.0.0.1:9090`.
- Status page: `http://127.0.0.1:9090/targets`, or query `up{job="mlc-agent"}`.

## Driving it with mlc-verify

Preconditions: Docker can pull the pinned `prom/prometheus:v3.5.0` image and run it with `--network host`.

- **Config only.** `uv run python scripts/ci/prometheus-scrape-check.py --out <dir>` runs
  `promtool check config` with a generated token file, starts Prometheus on a free 127.0.0.1 port with a
  copy of `targets/agents.json`, appends a target (`127.0.0.1:9` by default), waits until it is scraped and
  fails if the config was reloaded, the scrape URL or job is wrong, the target count did not grow by one, the
  target got a 401, or the token shows in the targets API. CI runs this as the `observability` job.
- **Against the fake stack.** `mlc-verify launch hunt`, then run the script with
  `--agent 127.0.0.1:<port from run.json> --token-file <run dir>/token --out .verify-evidence/<run_id>/observability-scrape`.
  Until the agent serves `/metrics` (#312) the added target's `lastError` is `404 Not Found`, which shows the
  token was accepted. With a wrong token file the script exits 1 with `agent refused the token` (401).
  `mlc-verify cleanup` afterwards.
- **Policy.** `uv run pytest -q tests/test_observability_scrape.py`.

## Gotchas

- `promtool check config` fails when the credentials file is missing, so it always runs with a mounted token
  file; never commit one to make it pass.
- The token is mounted under `/run/secrets`, not under `/etc/prometheus`: Docker cannot create a mount point
  inside a read-only config mount.
- The config has no self-scrape job, so use `/api/v1/status/runtimeinfo` (`lastConfigTime`), not a
  `prometheus_*` series, to check that no reload happened.
- Write `agents.json` with a temp file and rename, so Prometheus never reads a half-written file.
