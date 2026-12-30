# Bot commands and E-STOP

A user controls the bot only through commands on its socket; every stop path releases all inputs.

## Sub-features

- `cmd-estop` `estop` replies ok and the bot reports `stopped`.
- `cmd-pause-resume` `pause` then `resume` returns the bot to `running`.
- `cmd-resume-blocked` `resume` is refused while a safety rule is tripped.
- `cmd-invalid` an unknown command gets `ok: false` with an error, never a crash.
- `cmd-stop` `stop` replies ok and the bot reports `stopped`.
- `cmd-heartbeat` `heartbeat` replies ok and keeps the dead-man switch from tripping.
- `cmd-get-snapshot` `get_snapshot` replies ok with a state.v1 or state.v2 snapshot.
- `cmd-wrong-version` a command with another `schema_version` (2 included: only the state has a version 2) gets `ok: false`; the bot keeps its state.
- `contract-check` `mlc-contract-check` runs every command and state check against a running bot,
  prints one `PASS`/`FAIL` line per check, exits 0 only if all pass and leaves the bot paused on every
  exit path (Ctrl-C included). It sends no command once any snapshot shows `live_mode: true`.
  `--timeout` and `--pc-silent-after` must be finite and positive: `nan`, `inf`, `-inf`, 0 and negatives
  exit 2 with a usage error before anything is sent.
- `contract-check-sigterm` SIGTERM exits 143 with the bot paused from the moment the checker's own code
  starts (the handler is installed before zmq loads); a SIGTERM that lands before the first check runs
  skips every check and only sends the final pause.
- `contract-check-resume` an accepted `resume` passes when the bot reaches `running`. If a safety rule
  trips before that, a second `resume` must be refused (or reach `running`). A refusal passes only if a
  fresh `get_snapshot` shows a tripped rule.
- `agent-command` `POST /command` with body `{"cmd": ...}` (bearer token) forwards one command.v1 command
  to the bot socket and returns the bot's reply, `ok: false` replies included. Only `pause`, `resume`,
  `stop`, `estop`, `reload_config`, `get_snapshot`; `heartbeat`, unknown commands, extra fields or a
  non-object body get 422 and nothing reaches the socket. Bot down or silent: 504; invalid or
  mismatched reply: 502; the next command still works. The agent never sends a command on its own.
- `agent-estop-reachable` `POST /command` runs on its own threads (4), so estop reaches the bot within
  1 s while every other route is flooded and hung (state source, log FIFO, screenshot capture), and
  the agent still exits on SIGTERM (graceful shutdown capped at 3 s). Pinned by
  `tests/test_agent_estop_reachable.py`, which covers every route the app serves.

## How to get to it (user POV)

- The dashboard buttons (phase 4) send these commands; today, `POST /command` on the agent
  (`mlc-verify post`) or straight to the socket with `mlc-verify cmd`.
- The agent reads the socket from `MLC_COMMAND_ENDPOINT` (default `ipc://$XDG_RUNTIME_DIR/moonlight/command`).
- `mlc-contract-check [--state-endpoint ..] [--command-endpoint ..] [--state-file ..] [--timeout 5]
  [--pc-silent-after N]`, defaults as `mlc-fake-bot`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch with the scenario named below; doctor passes.

- **E-STOP.** Launch `hunt`. Run `mlc-verify cmd estop estop`, then `mlc-verify http /state after-estop`.
  The reply has `ok: true`; `snapshot.bot.state` is `stopped`.
- **Pause and resume.** Launch `hunt`. Run `mlc-verify cmd pause pause`, `mlc-verify cmd resume resume`,
  then `mlc-verify http /state after-resume`. Both replies `ok: true`; state is `running`.
- **Resume blocked.** Launch `black_frame`. Run `mlc-verify cmd resume resume-blocked`.
  Reply has `ok: false` and `error: "safety rule active"`.
- **Contract check.** Launch with a dead-man value: `mlc-verify launch hunt 2`. Run
  `mlc-verify contract contract-check-hunt`, then `mlc-verify cmd get_snapshot after-contract`.
  `exit` is 0, every line is `PASS` (including `dead-man: silent 2 s`), and the bot is `paused`.
  The dead-man line sends its own `heartbeat` and times the trip by the bot's snapshot `ts`, so a delayed check
  process does not fail a good bot, and a bot that trips before half of `--pc-silent-after` still fails.
  A `ts` more than 0.1 s in the future in any snapshot read so far, or one that is not a finite number, fails too,
  because it could hide an early trip. A delay cannot be placed from outside the process; these cases are proven in
  `tests/test_conformance_dead_man_delay.py`, `tests/test_functional_conformance_bot_clock_413.py` and
  `tests/test_conformance_snapshot_ts.py` (`get_snapshot` replies and a `ts` too large for a float).
- **Contract check, early SIGTERM.** Launch `hunt`, `resume`, start `.venv/bin/mlc-contract-check` with this
  run's endpoints and SIGTERM it 10-300 ms later. `exit` is 143, output is `TERMINATED` then
  `PASS  final pause`, and `get_snapshot` shows `paused`.
- **Contract check, tripped bot.** Launch `black_frame`, run `mlc-verify contract contract-check-black-frame`.
  `exit` is 0; the resume line passes because the refusal comes with a tripped rule.
- **Agent command.** Launch `hunt`. Run `mlc-verify post /command '{"cmd":"pause"}' agent-pause`, wait
  0.5 s, then `mlc-verify http /state agent-after-pause`; repeat with `stop` and `estop`.
  Each `status=200` with `ok: true`; state is `paused`, then `stopped`.
- **Agent command rejected.** `mlc-verify post /command '{"cmd":"heartbeat"}' agent-heartbeat` and
  `mlc-verify post /command '{"cmd":"pause","args":{"live_mode":true}}' agent-extra`: both `status=422`.
- **Agent command, bot down.** Kill the bot pid from `run.json`, then
  `mlc-verify post /command '{"cmd":"estop"}' agent-bot-down`: `status=504` within 2 s.
- **Estop under flood.** Launch `hunt`, open 45 concurrent `GET /state` and `GET /screenshot`
  requests (curl in the background), then `mlc-verify post /command '{"cmd":"estop"}' estop-under-flood`
  and `mlc-verify http /state after-estop-flood`: 200 within 1 s, `ok: true`, state `stopped`.

## Gotchas

- Read `/state` after a command; the reply alone is not proof the state changed.
- The helper accepts only commands in the contract; to prove `cmd-invalid`, use the unit test
  `tests/test_fake_bot.py::test_invalid_command_gets_error_reply` or `mlc-verify contract`, which sends
  an unknown command and a wrong-version command. The agent rejects unknown commands itself (422).
- `released_all` lives inside the bot, not in the state contract; `tests/test_agent_command.py` proves it rises for
  `pause`, `stop` and `estop` sent through the agent.
- `/health` stays `bot: ok` for up to 5 s after the bot dies; a 504 from `/command` is the faster signal.
- Broken bots (silent, dead, garbage, live mode on) are proven in `tests/test_conformance_broken_bot.py`;
  `mlc-verify` launches only the healthy fake bot.
- A bot killed mid-run is proven in `tests/test_conformance_functional.py`: the kill follows the
  check's first `PASS` line, not a fixed sleep.
- A rule tripping on the tick right after `resume` cannot be timed by hand; it is proven in
  `tests/test_conformance_resume_race.py`.
- A bot that stalls past `--timeout` cannot be timed by hand;
  `tests/test_functional_conformance_resume_retry.py` proves the checker then prints `FAIL  final pause`,
  exits non-zero and the bot still reads the `pause`.
- Without a dead-man value on `launch`, `mlc-verify contract` skips the dead-man check.
