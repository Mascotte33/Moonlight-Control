# Bot state snapshot

The full, contract-valid state of the bot: run state, live mode, vitals, position, activity, loop
timing and tripped safety rules.

## Sub-features

- `state-shape` every snapshot validates against `contract/state.v1.schema.json`.
- `state-live-mode-off` `bot.live_mode` is `false` in every automated run.
- `state-safety` a tripping scenario shows the rule in `safety.tripped` and the bot `paused`.
- `state-dead-man` with `mlc-fake-bot --pc-silent-after N`, N seconds without a command show
  `pc_silent` in `safety.tripped` and the bot `paused`.
- `state-file` the state file holds the latest snapshot and validates against state.v1.

## How to get to it (user POV)

- `GET /state` on the agent.

## Driving it with mlc-verify

Preconditions:

- A fresh launch with the scenario named below; doctor passes.

- **Normal.** Launch `hunt`, run `mlc-verify http /state state-hunt`. `status` is `ok`,
  `snapshot.bot.state` is `running`, `snapshot.bot.live_mode` is `false`.
- **Safety tripped.** Launch `black_frame`, run `mlc-verify http /state state-black-frame`.
  `snapshot.safety.tripped` contains `black_frame` and `snapshot.bot.state` is `paused`.
- **Dead-man and state file.** `mlc-verify launch hunt 2`, then `mlc-verify contract contract-check-hunt`.
  The lines `state file validates against state.v1` and `dead-man: silent 2 s -> pc_silent and paused`
  are `PASS`.

## Gotchas

- A safety scenario trips on the first snapshot, so doctor still passes; the bot is paused, not dead.
- `stuck` only trips after 20 snapshots (about 2 s at the launch rate).
- Every command, `get_snapshot` included, counts as a heartbeat; watch the published snapshots or
  `/state` to see the dead-man trip.
