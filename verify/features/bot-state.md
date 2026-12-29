# Bot state snapshot

The full, contract-valid state of the bot: run state, live mode, vitals, position, activity, loop
timing, tripped safety rules and, from a version 2 bot, the character and low supplies.

## Sub-features

- `state-shape` every snapshot validates against `contract/state.v1.schema.json` or
  `contract/state.v2.schema.json`, picked by its `schema_version` (1 or 2; anything else is `invalid`).
- `state-character` version 2 adds two optional fields: `character` (`level`, `stamina_minutes` 0 to 2520,
  `experience`, `account`, the position in the bot's rotation list) and `supplies_low`. Null means the bot
  could not read it. `/state`, `/ws/state` and `/metrics` work the same for both versions; version 1 with
  either field is `invalid`.
- `state-live-mode-off` `bot.live_mode` is `false` in every automated run.
- `state-safety` a tripping scenario shows the rule in `safety.tripped` and the bot `paused`.
- `state-dead-man` with `mlc-fake-bot --pc-silent-after N`, N seconds without a command show
  `pc_silent` in `safety.tripped` and the bot `paused`.
- `state-file` the state file holds the latest snapshot and validates against state.v1 or state.v2.
- `state-auth` `/state` (and every route except `GET /health`, WebSockets included) needs
  `Authorization: Bearer <MLC_TOKEN>`; a missing or wrong token gets 401 and the token is never echoed.
- `state-stream` `WS /ws/state` pushes the same `{status, snapshot}` payload as `GET /state`, first on
  connect and then on every change of snapshot or status (`ok`, `stale`, `no_bot`, `invalid`); a dead
  bot shows up as a `stale` push about 5 s after its last snapshot. A connection without a valid token is
  refused (403 at the handshake); a client that cannot take a message within 5 s is closed with 1013 and
  never holds up other clients or `/state`.
- `agent-token-required` `mlc-agent` refuses to start (non-zero exit, `mlc-agent: MLC_TOKEN ...`) when
  `MLC_TOKEN` is unset or shorter than 32 characters.

## How to get to it (user POV)

- `GET /state` on the agent with `Authorization: Bearer <MLC_TOKEN>`.
- `WS /ws/state` on the agent with the same header (the dashboard's live view).
- `mlc-deploy` reads `/state` on every host: it refuses to run while one reports `live_mode` true, and a
  host passes only with `status: ok` and `live_mode` false ([deploy](./deploy.md)).

## Driving it with mlc-verify

Preconditions:

- A fresh launch with the scenario named below; doctor passes.

- **Normal.** Launch `hunt`, run `mlc-verify http /state state-hunt`. `status` is `ok`,
  `snapshot.bot.state` is `running`, `snapshot.bot.live_mode` is `false`.
- **Character.** In the same `hunt` run, `snapshot.schema_version` is `2`, `snapshot.character` holds four
  integers and `snapshot.supplies_low` is `false`. Run `mlc-verify http /state state-hunt-later` a few seconds
  later: `character.experience` is higher.
- **Skills window closed.** Launch `skills_closed`, run `mlc-verify http /state state-skills-closed`. `status`
  is `ok`, every value in `snapshot.character` and `snapshot.supplies_low` is `null`.
- **Bot not updated yet.** Launch `old_bot`, run `mlc-verify http /state state-old-bot`. `status` is `ok`,
  `snapshot.schema_version` is `1`, with no `character` or `supplies_low`. `mlc-verify contract contract-old-bot`
  exits 0.
- **Safety tripped.** Launch `black_frame`, run `mlc-verify http /state state-black-frame`.
  `snapshot.safety.tripped` contains `black_frame` and `snapshot.bot.state` is `paused`.
- **Token.** After a `hunt` launch, `mlc-verify http /state state-auth-ok` answers (mlc-verify sends the
  run's throwaway token from `/tmp/mlc-verify/current/token`). Then
  `curl -s -o /dev/null -w '%{http_code}' 127.0.0.1:$PORT/state` prints `401`, as does the same call with
  `-H 'Authorization: Bearer wrong'`. `grep -c "$(cat /tmp/mlc-verify/current/token)" /tmp/mlc-verify/current/agent.log`
  prints `0`.
- **Stream.** After a `hunt` launch, `mlc-verify ws /ws/state ws-state-hunt 5` prints
  `received=5 statuses=['ok'] without_token=403`; the evidence holds five messages with distinct
  `snapshot.ts`, `snapshot.bot.live_mode` `false`.
- **Stream, bot lost.** Kill the bot's process group (`pids.bot` in `/tmp/mlc-verify/current/run.json`,
  `kill -TERM -- -<pid>`), then `mlc-verify ws /ws/state ws-state-bot-lost 2` prints
  `statuses=['ok', 'stale']`: the stale push arrives without any new snapshot.
- **No token, no agent.** `env -u MLC_TOKEN MLC_PORT=0 uv run mlc-agent` exits non-zero with
  `mlc-agent: MLC_TOKEN is not set`; `MLC_TOKEN=abc uv run mlc-agent` exits with `too short`.
- **Dead-man and state file.** `mlc-verify launch hunt 2`, then `mlc-verify contract contract-check-hunt`.
  The lines `state file validates against state.v1 or state.v2` and `dead-man: silent 2 s -> pc_silent and paused`
  are `PASS`.

## Gotchas

- The stream sends only on change; with the fake bot at `--rate 10` that is about 10 messages a second.
  A quiet stream is not a lost one: read `snapshot.ts` for the age of what you see.

- `mlc-verify launch` writes a fresh token per run (mode 0600) and never prints it; read it from the
  run dir if you need curl.

- A safety scenario trips on the first snapshot, so doctor still passes; the bot is paused, not dead.
- `supplies_low` is `true` only in `low_hp`; experience stands still while the bot is not running.
- `stuck` only trips after 20 snapshots (about 2 s at the launch rate).
- Every command, `get_snapshot` included, counts as a heartbeat; watch the published snapshots or
  `/state` to see the dead-man trip.
