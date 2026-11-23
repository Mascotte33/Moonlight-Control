# Agent health

The agent tells a user whether the bot behind it is healthy: `ok`, `stale` (no update for 5 s),
`no_bot` (no state file) or `invalid` (state breaks the contract).

## Sub-features

- `health-ok` reports `bot: ok` while the bot publishes.
- `health-stale` reports `stale` once the bot stops publishing.
- `health-no-bot` reports `no_bot` before the bot ever wrote state.

## How to get to it (user POV)

- `GET /health` on the agent.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes.

- **Healthy.** Run `mlc-verify http /health health-ok`. Body is `{"agent": "ok", "bot": "ok"}`.
- **Stale.** Stop the bot process only (`kill -STOP` on the `bot` pid in `/tmp/mlc-verify/current/run.json`),
  wait 6 s, run `mlc-verify http /health health-stale`. `bot` is `stale`. Resume with `kill -CONT`.

## Gotchas

- `stale` is measured from the snapshot `ts`, so a paused bot that still publishes is not stale.
- `no_bot` can only be seen by starting the agent without the bot; launch always starts both.
