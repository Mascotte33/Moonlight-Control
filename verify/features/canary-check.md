# Canary alert check

`mlc-canary-check` runs the real observability stack on the control PC and proves one real alert from the canary
(#319). It brings the stack up, checks the listeners and the scrape, runs the fault simulation, stops
`moonlight-bot` on the canary, waits for the bot-down alert and for Alertmanager to send it to the phone hub, starts the
bot, and waits for the resolve and the RESOLVED send. `live_mode` stays false and no game input is sent.

## Sub-features

- `canary-check-refusals`: exits 2 before any action when `MLC_LIVE_MODE` is not `false`, `MLC_TOKEN` is unset,
  the inventory has no single canary, or the canary does not report `live_mode` false.
- `canary-check-preflight`: `infra/observability/targets/agents.json` must list the canary's `address:port` from
  the inventory, and the `.env` file must exist.
- `canary-check-listeners`: `ss -ltn` must show 9090, 9093 and 3000, each on 127.0.0.1 or a Tailscale IP only.
- `canary-check-alert`: before the stop `/health` and `/state` must pass and no bot-down alert may be firing for
  the canary, else the check fails without stopping the bot. It also fails without stopping the bot when a bot-down
  alert fired for the canary in the last 360 s (`ALERTS` history), because its RESOLVED send may still be held by
  the 5 min group interval and would pass for the new FIRING send; run it again later. Then `MlcBotStale`, `MlcNoBot` or `MlcBotStopped`
  fires for the canary's `worker` label within 180 s (a clean stop of the bot raises `MlcBotStale`), and
  Alertmanager's `alertmanager_notifications_total{integration="webhook"}` rises with no rise in
  `alertmanager_notifications_failed_total`. The resolve and the RESOLVED send follow. Each send is waited for up to
  420 s, because an earlier alert group for the same host holds it back for the 5 min group interval.
- `canary-check-restart`: once it stopped the bot it always starts it again, also after a failure, Ctrl-C (exit
  130) or SIGTERM (exit 143), and waits for `/health` and `/state` to pass. A failed restart is reported as a
  manual step.
- `canary-check-evidence`: `.verify-evidence/canary-check-<ts>/` holds `summary.txt`, `issue-comment.md`,
  `listeners.txt`, `up.log`, both bot journals and the fault-sim report. `wsl-restart` reports whether Docker is
  enabled and every service is `restart: unless-stopped`.

## How to get to it (user POV)

On the control PC, in the Ubuntu-24.04 distro, with the canary online on Tailscale:

1. With `mlc-hub` running and the phone subscribed ([Phone push](./phone-push.md)), start the relay socket
   (`systemctl enable --now mlc-hub-relay.socket`, see [Hub](./hub.md)) and render the config:
   `MLC_HUB_URL=http://hub-relay:8788 scripts/observability/render-alertmanager.py --out ~/.config/mlc/alertmanager.yml`.
2. Copy `infra/observability/.env.example` to `infra/observability/.env` and point the paths at your files
   (Grafana password, agent token, rendered Alertmanager config, hub alert secret). Keep
   `MLC_OBS_HUB_SOCKET_DIR=/run/mlc-hub`; an older `.env` without it makes `docker compose up` fail.
3. Put the canary's Tailscale `address:8787` and its worker name in `infra/observability/targets/agents.json`.
4. `MLC_TOKEN=<agent token> uv run mlc-canary-check` (about 20 minutes; `--skip-fault-sim` saves 9).
5. Check the phone for the firing and resolved notifications, then
   `gh issue comment 319 --body-file .verify-evidence/canary-check-<ts>/issue-comment.md`.

Rollback: `docker compose -f infra/observability/compose.yml down`.

## Driving it with mlc-verify

- `uv run pytest -q tests/test_canary_check.py` drives every step with a fake canary: full pass, live-mode refusal
  before any action, wildcard and LAN listeners, a kept state file raising `MlcBotStale`, a send held by the group
  interval, an already stale canary, an already firing or just resolved alert, a bad Prometheus answer, an alert
  that never fires, a failed phone send, Ctrl-C after the stop, failed stop and restart.

## Gotchas

- Stopping the bot service leaves `state.json` behind, so the agent reports `stale` and `MlcBotStale` is the alert
  a real stop raises. `MlcNoBot` (the state file is missing) and `MlcBotStopped` count too.
- The token file must be readable by the Alertmanager container; the rendered config refers to it, never contains
  it.
