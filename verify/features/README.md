# Moonlight Control verification map

The maintained source for verifying user-facing behaviour. Read this index, then use the matching
feature file as the recipe.

## Baseline preconditions

- `uv sync` has run; commands run from the repo root.
- One run launched with `mlc-verify launch <scenario>`; `mlc-verify doctor` passes.
- Never drive a run this verification did not launch.
- A custom `MLC_VERIFY_ROOT` must be short: the run's `ipc://` socket paths are limited to 107 bytes.
  Tests use the `ipc_root` fixture from `tests/conftest.py`, never `tmp_path`.
- Tests never pick a port themselves: `tests/own_port.py` starts a server on a port that the started process
  owns (retried only on "address already in use"), serves in-process apps on port 0 and holds dead ports closed.
  A server that must refuse to start gets port 0, so a broken guard keeps running and fails the test.
  Its cleanup tests also hold without `signal.SIGKILL`, which Windows does not have.
  Proof: `uv run pytest -q tests/test_own_port.py`.

## Driving conventions

- Start each recipe from a fresh launch unless it says otherwise.
- Commands are literal. Wait on observable state (doctor, `/state`), never fixed sleeps longer than 1 s.

## Proof and skip reporting

- Capture the action and the resulting state, each as evidence files.
- Record the feature ID and the entry point with each artifact.
- An unreachable path is reported with the command tried and the unmet precondition.

## Phase 3 gate

`uv run pytest -q tests/test_agent_end_to_end.py` runs the real `mlc-fake-bot` and `mlc-agent` processes
together: refusal without a token, then state, WS state, pause, resume, estop, logs and screenshot (503
without a display), with `live_mode` false throughout.
Run it after any change to the agent, the fake bot or the contract.

## Feature entry contract

Each file: H1 title, one paragraph, then exactly `Sub-features`, `How to get to it (user POV)`,
`Driving it with mlc-verify`, `Gotchas`.

## Features

- [Agent health](./agent-health.md): bot status as the agent reports it (ok, stale, no bot, invalid).
- [Agent metrics](./agent-metrics.md): Prometheus `GET /metrics` (bot status, state, tripped safety, live mode, state age), behind the token.
- [Agent logs](./agent-logs.md): last N lines of the bot log file (`GET /logs`), path from `MLC_LOG_FILE` only.
- [Agent screenshot](./agent-screenshot.md): PNG of the worker's X11 screen (`GET /screenshot`), 503 with a reason when no display, Wayland or capture error.
- [Dashboard](./dashboard.md): `/dashboard` page with token entry (sessionStorage only) and live bot status; WS token as subprotocol; `dashboard-all` release check and smoke.
- [Observability dashboard](./observability-dashboard.md): provisioned Grafana fleet table and alert list.
- [Bot state snapshot](./bot-state.md): the live state the dashboard will show.
- [Bot commands and E-STOP](./bot-commands.md): pause, resume, stop, estop and safety blocking, sent to the socket or through the agent `POST /command`.
- [Firmware serial protocol](./firmware-protocol.md): replies, release-all, watchdog.
- [Firmware flash script](./firmware-flash.md): stop the bot, `X`, 1200-baud touch, avrdude, `PONG`; refusals before any change; `firmware_flash.yml` installs and runs it, failing the play when not verified.
- [Weekly progress GIF](./progress-gif.md): the scheduled recording of the fake stack.
- [Machine base role](./infra-base.md): X11 autologin, no blanking or lock, no lid sleep, idempotent.
- [CI VM role](./infra-ci-vm.md): docker on loopback, pwsh, pinned uv and three `Restart=always` runners on `mlc-ci`.
- [Bot service role](./infra-bot-service.md): user unit with watchdog and restart; `X` on every stop.
- [Bot release role](./infra-bot-release.md): pinned Moonlight ref in `~/moonlight-releases/<sha>`, `X` before the symlink switch, keeps 3.
- [Machine Tailscale role](./infra-tailscale.md): retried install, tagged join, agent bind, idempotent.
- [Wake-on-LAN power wake](./power-wake.md): `wol` role sets `wol g` on the wired NIC across reboots; `mlc-power wake` sends the magic packet and waits for `/health`.
- [Canary-first deploy](./deploy.md): `mlc-deploy` rolls a bot or agent release canary first, checks `/health` and `/state`, rolls back a failed host.
- [Fleet hub](./hub.md): `mlc-hub` on the control PC, `GET /api/fleet` with every worker's health, bot state, `live_mode` and staleness; 127.0.0.1 and hub token only.
- [Phone app](./phone-app.md): installable app from `mlc-hub` at `/app/`: fleet, worker, logs, screenshot, E-STOP, stop and pause; no live mode.
- [Phone alerts](./phone-push.md): alerts from Alertmanager through `mlc-hub` as encrypted Web Push to every subscribed phone, firing and resolved.
- [Agent service role](./infra-agent-service.md): mlc-agent at a pinned sha, Tailscale-only bind, one-run rollback.
- [Panel Progress tab](./progress-panel.md): feature map, latest evidence and merged-PR timeline in the local panel.
- [Panel Board tab](./panel-board.md): GitHub project board columns and cards in the local panel.
- [Nightly HIL run](./nightly-hil.md): scheduled self-hosted smoke against the real Arduino, live_mode false.
- [Agent token export](./token-export.md): daily usage rows on agent-data for the auditor.
- [PR review and functional test triggers](./pr-ai-checks.md): AI checks run once per head SHA for any actor.
- [Lead inbox watchdog](./lead-inbox.md): READY, STALLED and HEARTBEAT messages so stalled work reaches the Lead.
- [Phase report generator](./phase-report.md): README phase section, charts, experiment data and review pages generated from `metrics.jsonl`.
- [Observability stack](./observability-stack.md): Prometheus, Alertmanager and Grafana in WSL2 compose, 127.0.0.1 ports, pinned images, secrets from files, no anonymous or admin API.
- [Phase close-out issue](./phase-close.md): one `Phase N close-out` issue when a phase's issues and PRs are done.
- [Prometheus agent scrape](./observability-scrape.md): one `mlc-agent` job on `/metrics` every 15 s, targets from `agents.json` (loopback or Tailscale only), token from a mounted file.
- [Prometheus alert rules](./observability-rules.md): one rule per agent alert condition plus agent down and live mode, promtool-tested, severity and host on each.
- [Alertmanager to the phone hub](./observability-hub-webhook.md): critical and warning alerts to the hub, grouped by host, secret only from a file outside the repo.
- [Fault simulation](./observability-fault-sim.md): `mlc-fault-sim` puts five faults on the fake stack; each alert fires, reaches a fake phone through the hub and resolves.
- [Canary alert check](./canary-check.md): `mlc-canary-check` runs the real stack, stops the bot on the canary, and proves the hub accepts the alert for the phone and that it resolves (#319).
