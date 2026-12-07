# Bot commands and E-STOP

A user controls the bot only through commands on its socket; every stop path releases all inputs.

## Sub-features

- `cmd-estop` `estop` replies ok and the bot reports `stopped`.
- `cmd-pause-resume` `pause` then `resume` returns the bot to `running`.
- `cmd-resume-blocked` `resume` is refused while a safety rule is tripped.
- `cmd-invalid` an unknown command gets `ok: false` with an error, never a crash.
- `cmd-stop` `stop` replies ok and the bot reports `stopped`.
- `cmd-heartbeat` `heartbeat` replies ok and keeps the dead-man switch from tripping.
- `cmd-get-snapshot` `get_snapshot` replies ok with a state.v1 snapshot.
- `cmd-wrong-version` a command with another `schema_version` gets `ok: false`; the bot keeps its state.
- `contract-check` `mlc-contract-check` runs every command and state check against a running bot,
  prints one `PASS`/`FAIL` line per check, exits 0 only if all pass and leaves the bot paused on every
  exit path (Ctrl-C included). It sends no command once any snapshot shows `live_mode: true`.

## How to get to it (user POV)

- The dashboard buttons (phase 4) send these commands; today, `mlc-verify cmd`.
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
- **Contract check, tripped bot.** Launch `black_frame`, run `mlc-verify contract contract-check-black-frame`.
  `exit` is 0; the resume line passes because the refusal comes with a tripped rule.

## Gotchas

- Read `/state` after a command; the reply alone is not proof the state changed.
- The helper accepts only commands in the contract; to prove `cmd-invalid`, use the unit test
  `tests/test_fake_bot.py::test_invalid_command_gets_error_reply` until the agent exposes commands,
  or `mlc-verify contract`, which sends an unknown command and a wrong-version command.
- Broken bots (silent, dead, garbage, live mode on) are proven in `tests/test_conformance_broken_bot.py`;
  `mlc-verify` launches only the healthy fake bot.
- Without a dead-man value on `launch`, `mlc-verify contract` skips the dead-man check.
