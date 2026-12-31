# Fleet hub

`mlc-hub` runs on the control PC and answers `GET /api/fleet` with every worker in
`infra/observability/targets/agents.json`: its name, the agent `/health`, the bot status and state,
`live_mode`, the snapshot age and the age of the last good poll. It polls `/health` and `/state`
of each agent and never sends game input. It also serves the [phone app](./phone-app.md) and passes its
pause, stop and E-STOP to the agent of one worker, which sends them to the bot's command socket.

## Sub-features

- `hub-fleet` lists one row per worker with `status: ok`, `health`, `bot_status`, `bot_state`,
  `live_mode`, `state_age_s` and `last_ok_age_s`.
- `hub-stale` marks a worker `stale` when its agent does not answer within `MLC_HUB_AGENT_TIMEOUT`
  (default 2 s, above 0 and at most 30); the other rows still answer within that time.
- `hub-unreachable` marks a worker `unreachable` when its agent refuses the connection, answers
  non-200 (a wrong agent token gives `answered 401`) or sends a body that is not a JSON object
  or holds a value of the wrong kind (a `ts` out of range, nested or unprintable text). One bad reply never hides the other rows.
  Rows that are not `ok` carry `null` health, state and `live_mode`; `last_ok_age_s` says how old the last good poll is.
- `hub-auth` needs `Authorization: Bearer <hub token>` on every path except the static phone app
  files under `/app/` (GET and HEAD, no data in them); `/docs` and `/openapi.json` are 401 without it, 404 with it; the compare is constant time.
- `hub-command` takes `POST /api/worker/command?worker=<name>` with `{"cmd": "pause"|"stop"|"estop"}` only;
  anything else (`resume`, `live_mode`, extra fields) is 422, an unknown worker 404. An agent that does not answer
  in time is 504, one that refuses the connection 502.
  A page reload can cancel a request before the hub gets it, so the phone app shows a stop with no answer as not confirmed.
- `hub-logs` and `hub-screenshot` read `GET /api/worker/logs?worker=&lines=1..200` and
  `GET /api/worker/screenshot?worker=` from the agent, never cached.
- `hub-bind` binds 127.0.0.1 only; `MLC_HUB_BIND=0.0.0.0` or a Tailscale IP stops it at start.
- `hub-targets` skips a target group without `labels.worker` or a `host:port` target with a
  warning, so one bad group never hides the others; a group with several targets names each
  `<worker>@<host:port>`. The agent token is sent to every target, so only 127.0.0.1 and Tailscale
  IPv4 addresses (`100.64.0.0/10`) are accepted; names and public addresses are skipped.

## How to get to it (user POV)

- `uv run mlc-hub` on the control PC with `MLC_HUB_TOKEN_FILE` (a file outside the repo, at least
  32 ASCII chars), `MLC_TOKEN` (the agent token; the hub refuses to start when both are equal), optional `MLC_HUB_TARGETS` (default
  `infra/observability/targets/agents.json` in the repo, from any directory), `MLC_HUB_PORT` (default 8788) and `MLC_HUB_AGENT_TIMEOUT`.
  Phone alerts need more variables: see [Phone alerts](./phone-push.md).
- As a service on the control PC: `infra/hub/mlc-hub.service` runs it from `/opt/moonlight-control`, with
  `MLC_TOKEN` and `MLC_HUB_VAPID_SUBJECT` in `/etc/mlc/hub.env` (owner root, mode 0600) and `hub_token`, `hub_alert_secret`, `vapid.pem`
  and `agents.json` in `/etc/mlc/hub/` (root only). `infra/hub/mlc-hub-relay.socket` lets Alertmanager's container
  reach it. `systemctl enable --now mlc-hub.service mlc-hub-relay.socket` starts both and brings them back when WSL
  restarts; `tailscale serve --bg 8788` opens the hub to the tailnet over HTTPS and also survives a restart.
  To restart the relay, run `systemctl stop mlc-hub-relay.socket mlc-hub-relay.service`, then `systemctl start mlc-hub-relay.socket`.
  Stop both in one command: a socket left listening starts the service again on the next alert, and systemd refuses
  to start the socket while its service is running.
- An unexpected error while polling a worker shows it as `unreachable` and logs a warning with the traceback
  (`journalctl -u mlc-hub.service`), with the agent token replaced by `[agent token]`. The same failure of that worker
  (same exception type, raised by the same lines) is not logged again until a poll of it succeeds; `GET /api/fleet` keeps showing it.
- `curl -s -H "Authorization: Bearer $(cat <token file>)" 127.0.0.1:8788/api/fleet`.
- The phone app reaches it through `tailscale serve`; the hub itself never listens on Tailscale.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes.

- **Fleet, auth, bind, one worker killed.** Run `mlc-verify hub hub-fleet`. It starts a second fake
  bot and agent as `worker-b`, uses the run's agent as `worker-a`, writes the hub token to
  `hub.token` in the run directory and starts `mlc-hub`. PASS lines: both workers `ok` with health,
  bot state and `live_mode`; 401 without and with a wrong hub token; `MLC_HUB_BIND=0.0.0.0` refused;
  after `SIGKILL` on worker-b's agent, worker-b is `unreachable` and worker-a is `ok`; the hub keeps
  running; `live_mode` false throughout. It stops the processes it started; `mlc-verify cleanup` after.
- **Slow agent.** `uv run pytest -q tests/test_hub_end_to_end.py` also stops one agent with `SIGSTOP`:
  that worker is `stale` and the fleet still answers in under 3 s.

## Gotchas

- The token file is refused when it resolves inside the repo, symlinks included.
- `stale` means the agent did not answer in time; a bot that stopped publishing shows as
  `ok` with `bot_status: stale` from the agent.
- `state_age_s` compares the worker's clock with the control PC's, so it can be off or negative when
  the clocks differ; use `bot_status` to tell a stale bot.
- `mlc-hub` starts with an empty fleet when the targets file is `[]`.
