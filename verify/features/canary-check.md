# Canary alert check

`mlc-canary-check` runs the real observability stack on the control PC and proves one real alert from the canary
(#319). It brings the stack up, checks the listeners and the scrape, runs the fault simulation, stops
`moonlight-bot` on the canary, waits for the bot-down alert and for Alertmanager to send it to Telegram, starts the
bot, and waits for the resolve and the RESOLVED send. `live_mode` stays false and no game input is sent.

## Sub-features

- `canary-check-refusals`: exits 2 before any action when `MLC_LIVE_MODE` is not `false`, `MLC_TOKEN` is unset,
  the inventory has no single canary, or the canary does not report `live_mode` false.
- `canary-check-preflight`: `infra/observability/targets/agents.json` must list the canary's `address:port` from
  the inventory, and the `.env` file must exist.
- `canary-check-listeners`: `ss -ltn` must show 9090, 9093 and 3000, each on 127.0.0.1 or a Tailscale IP only.
- `canary-check-alert`: `MlcNoBot` or `MlcBotStopped` fires for the canary's `worker` label within 180 s, and
  Alertmanager's `alertmanager_notifications_total{integration="telegram"}` rises with no rise in
  `alertmanager_notifications_failed_total`. The resolve and the RESOLVED send follow (the send can take up to the
  5 min group interval).
- `canary-check-restart`: once it stopped the bot it always starts it again, also after a failure, Ctrl-C (exit
  130) or SIGTERM (exit 143), and waits for `/health` and `/state` to pass. A failed restart is reported as a
  manual step.
- `canary-check-evidence`: `.verify-evidence/canary-check-<ts>/` holds `summary.txt`, `issue-comment.md`,
  `listeners.txt`, `up.log`, both bot journals and the fault-sim report. `wsl-restart` reports whether Docker is
  enabled and every service is `restart: unless-stopped`.

## How to get to it (user POV)

On the control PC, in the Ubuntu-24.04 distro, with the canary online on Tailscale:

1. Telegram: put the bot token in a file outside the repo (`chmod 600`), then render the config with the
   default token path: `MLC_TELEGRAM_CHAT_ID=<chat id> scripts/observability/render-alertmanager.py --out ~/.config/mlc/alertmanager.yml`.
2. Copy `infra/observability/.env.example` to `infra/observability/.env` and point the four paths at your files
   (Grafana password, agent token, rendered Alertmanager config, Telegram token).
3. Put the canary's Tailscale `address:8787` and its worker name in `infra/observability/targets/agents.json`.
4. `MLC_TOKEN=<agent token> uv run mlc-canary-check` (about 20 minutes; `--skip-fault-sim` saves 9).
5. Check the Telegram chat for the FIRING and RESOLVED messages, then
   `gh issue comment 319 --body-file .verify-evidence/canary-check-<ts>/issue-comment.md`.

Rollback: `docker compose -f infra/observability/compose.yml down`.

## Driving it with mlc-verify

- `uv run pytest -q tests/test_canary_check.py` drives every step with a fake canary: full pass, live-mode refusal
  before any action, wildcard and LAN listeners, an alert that never fires, a failed Telegram send, Ctrl-C after the
  stop, failed stop and restart.

## Gotchas

- Stopping the bot service makes the agent report `no_bot`, so `MlcNoBot` is the usual alert; `MlcBotStopped`
  counts too.
- The token file must be readable by the Alertmanager container; the rendered config refers to it, never contains
  it.
