# Observability stack

`infra/observability/compose.yml` runs Prometheus, Alertmanager and Grafana on the control PC in WSL2
(Ubuntu-24.04, never the game distro). Images are pinned by version tag and sha256 digest, data lives in
named volumes, and every published port is `127.0.0.1:<port>:<port>`. No secret is in the repo: the Grafana
admin password and the agent token are compose secrets read from files outside the repo, mounted read-only
under `/run/secrets/`.

## Sub-features

- `obs-loopback-ports`: Prometheus `127.0.0.1:9090`, Alertmanager `127.0.0.1:9093`, Grafana
  `127.0.0.1:3000`; no `network_mode: host`; Alertmanager clustering off (`--cluster.listen-address=`).
- `obs-pinned-images`: `prom/prometheus:v3.5.0`, `prom/alertmanager:v0.28.1`, `grafana/grafana:12.1.1`,
  `alpine/socat:1.8.0.3`, each with its `@sha256:` digest.
- `obs-secrets-from-files`: `MLC_OBS_GRAFANA_PASSWORD_FILE`, `MLC_OBS_AGENT_TOKEN_FILE` and
  `MLC_OBS_HUB_ALERT_SECRET_FILE` name the files; compose refuses to start without them. Grafana reads
  `GF_SECURITY_ADMIN_PASSWORD__FILE`. Alertmanager gets the hub alert secret at
  `/run/secrets/hub_alert_secret`, the `credentials_file` path in `alertmanager.yml`.
- `obs-alertmanager-config`: `MLC_OBS_ALERTMANAGER_CONFIG` names the config rendered by
  `scripts/observability/render-alertmanager.py`; compose refuses to start without it.
- `obs-hub-relay`: Alertmanager cannot reach the hub on the host's 127.0.0.1, so it posts to the `hub-relay`
  container, which forwards to the unix socket in `MLC_OBS_HUB_SOCKET_DIR`; `mlc-hub-relay.socket` on the host
  passes that on to `127.0.0.1:8788`. The relay sits alone with Alertmanager on an internal network, publishes
  no port, and the hub still asks for the alert secret.
- `obs-no-anonymous`: Grafana anonymous access and sign-up off; `/api/search` without credentials is 401.
- `obs-no-admin-api`: Prometheus runs without `--web.enable-admin-api` and `--web.enable-lifecycle`;
  reload the config with `docker compose kill -s SIGHUP prometheus` (Alertmanager the same way).
- `obs-policy-check`: `tests/test_observability_compose.py` fails on a port without a 127.0.0.1 or
  Tailscale host (checked with `mlc.agent.bind.allowed_bind_host`, the `MLC_BIND` rule), host networking, an
  unpinned image, a literal password or token, a secret file not taken from an env var, or an admin flag.
  CI's `observability-compose` job runs `docker compose config` with `.env.example` in a pinned `docker:cli`
  container; the python job runs the test.
- `obs-ci-real-up`: when a PR changes `infra/observability/`, `verify/scripts/mlc-verify`,
  `src/mlc/observability/`, `scripts/observability/render-alertmanager.py` or `.github/workflows/ci.yml`, the same job also runs `mlc-verify observability ci` (throwaway secrets, project
  `mlc-obs-verify-<run id>-<attempt>`, free 127.0.0.1 ports, no hub socket so no alert leaves the stack), then
  the real-Docker tests in `tests/test_observability_stack_verify.py` with `MLC_DOCKER_TESTS=1` (a change to that
  file starts them too), and removes every project in an `always()` step (one failed
  `down` does not skip the rest, and still fails the step). Step limits are 3 (verify), 2 (browser) and 5
  minutes (tests), under a 15 minute job limit. Other PRs only get `config -q`; a plain
  pytest run skips the real-Docker tests. On failure the last 100 log lines
  per container are printed in the job log, with the generated secrets replaced by `[redacted]`.

## How to get to it (user POV)

- In the Ubuntu-24.04 WSL distro: put the Grafana password, the agent token and the hub alert secret in files
  outside the repo (Grafana runs as uid 472: `sudo chgrp 472` and `chmod 640` on its password file; Alertmanager
  runs as uid 65534: `sudo chgrp 65534` and `chmod 640` on the hub alert secret; `chmod 600` on the agent token).
  Render the Alertmanager config with `scripts/observability/render-alertmanager.py`. Copy
  `infra/observability/.env.example` to `.env` beside it and point `MLC_OBS_GRAFANA_PASSWORD_FILE`,
  `MLC_OBS_AGENT_TOKEN_FILE`, `MLC_OBS_ALERTMANAGER_CONFIG` and `MLC_OBS_HUB_ALERT_SECRET_FILE` at them, and
  `MLC_OBS_HUB_SOCKET_DIR` at `/run/mlc-hub` (start `mlc-hub-relay.socket` first, see [Hub](./hub.md)), then
  `docker compose -f infra/observability/compose.yml up -d`.
- Open `http://127.0.0.1:3000` on the PC and log in as `admin` with the password from the file.

## Driving it with mlc-verify

Preconditions:

- Docker with the compose plugin (2.24.4 or newer). No launch run is needed. The run takes free loopback ports,
  so it works beside a running stack.

- **Up, probe, down.** `verify/scripts/mlc-verify observability <name>` runs `compose config` with
  `.env.example`, writes random secrets to a temp dir outside the repo, ignores inherited `MLC_OBS_*` and
  `COMPOSE_*` variables and any `.env` file, moves each published port to a free loopback port, brings the stack
  up under its own project name, waits for `/api/health` and `/-/ready`, probes, waits until 20 s after `up`,
  then `down -v` and deletes the temp dir (also on SIGINT and SIGTERM). `MLC_VERIFY_RUN_ID` replaces the
  process id in the project name. Evidence in `.verify-evidence/observability-<ts>/<name>/`: `config.log`,
  `resolve.log`, `up.log`, `ps.log`, `listeners.txt`, `probes.json`, `logs.log` (failures only), `down.log` and
  `summary.txt`, every line `PASS` (the non-loopback reachability line is `SKIP` on a host with no non-loopback
  IPv4). `DETAIL` lines name the failing port or container.
- What it proves: every variable compose needs is set; each shipped port is published on `127.0.0.1`, listens
  there only and is refused on every non-loopback host IP; no container exits or restarts; `promtool check
  ready` inside the Prometheus container reaches every Alertmanager Prometheus discovered; Grafana is 401
  anonymous, 200 with the secret file password, 401 with `admin:admin`; Prometheus answers `admin APIs
  disabled` and refuses `/-/reload`; both Prometheus and Alertmanager are healthy.
- If `up` cannot be tried (compose config fails or a port is not on 127.0.0.1), the run fails without starting
  anything.

## Gotchas

- The stack has no scrape targets or alert rules yet; the agent token is mounted for the scrape config
  that comes later.
- Exposing on the Tailscale IP means changing the host part of a port to a literal `100.64.0.0/10` address;
  the policy test refuses an env var in the host part because it cannot validate it.
- Do not probe from the Prometheus container with busybox `wget` or `ping`: under WSL with a DNS search domain
  they can resolve a service name to a public address. `promtool` resolves it as Prometheus does.
- `docker compose config` prints interpolated values; it never prints secret file contents.
