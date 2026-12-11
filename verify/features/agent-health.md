# Agent health

The agent tells a user whether the bot behind it is healthy: `ok`, `stale` (no update for 5 s),
`no_bot` (no state file), `invalid` (state breaks the contract) or `unreadable` (the state read
did not finish within 1 s, e.g. a hung file system or a FIFO in place of the state file).

## Sub-features

- `health-ok` reports `bot: ok` while the bot publishes.
- `health-stale` reports `stale` once the bot stops publishing.
- `health-no-bot` reports `no_bot` before the bot ever wrote state.
- `health-unreadable` reports `unreadable` within about 1 s when the state read hangs; `/state` and
  `/ws/state` report the same status, and the next read retries. Past 4 hung reads it
  retries after 20 s, doubling per extra hung read up to 5 min, so a state file put back is read again.
- `health-open` answers without `Authorization`; every other path, `/health/` included, is 401.

## How to get to it (user POV)

- On a laptop the agent runs as `mlc-agent.service` from [agent_service](./infra-agent-service.md);
  `/health` answers on the Tailscale IP only.

- `GET /health` on the agent. It is the only route that needs no `MLC_TOKEN`, so liveness probes
  work without the secret.
- `mlc-power wake <host>` polls `/health` on the host's `ansible_host` to tell that a woken laptop is
  up ([Wake-on-LAN](./power-wake.md)).
- `mlc-deploy` needs `agent: ok` from `/health` on each host after a release ([deploy](./deploy.md)).

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. Doctor is the agent-health smoke check: processes,
  `/health`, a fresh state file and the served dashboard.

- **Healthy.** Run `mlc-verify http /health health-ok`. Body is `{"agent": "ok", "bot": "ok"}`.
- **Open without token.** `curl -s 127.0.0.1:$PORT/health` (no header) returns the same body;
  `curl -s -o /dev/null -w '%{http_code}' 127.0.0.1:$PORT/health/` prints `401`.
- **Stale.** Stop the bot process only (`kill -STOP` on the `bot` pid in `/tmp/mlc-verify/current/run.json`),
  wait 6 s, run `mlc-verify http /health health-stale`. `bot` is `stale`. Resume with `kill -CONT`.
- **Unreadable.** `kill -STOP` the `bot` pid and its children (`pgrep -P`; not the process group,
  the agent shares it), replace `state.json` in the run directory with a FIFO
  (`rm state.json && mkfifo state.json`), run `mlc-verify http /health health-unreadable`: `bot` is
  `unreadable`; each read waits at most 1 s for the file. Then `kill -CONT` the same pids and run
  `mlc-verify post /command '{"cmd":"estop"}' estop-while-state-hung`: 200 with `ok: true`, even
  with 90 hung `/state` and `/health` requests open.

## Gotchas

- `stale` is measured from the snapshot `ts`, so a paused bot that still publishes is not stale.
- `no_bot` can only be seen by starting the agent without the bot; launch always starts both.
