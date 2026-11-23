# Bot commands and E-STOP

A user controls the bot only through commands on its socket; every stop path releases all inputs.

## Sub-features

- `cmd-estop` `estop` replies ok and the bot reports `stopped`.
- `cmd-pause-resume` `pause` then `resume` returns the bot to `running`.
- `cmd-resume-blocked` `resume` is refused while a safety rule is tripped.
- `cmd-invalid` an unknown command gets `ok: false` with an error, never a crash.

## How to get to it (user POV)

- The dashboard buttons (phase 4) send these commands; today, `mlc-verify cmd`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch with the scenario named below; doctor passes.

- **E-STOP.** Launch `hunt`. Run `mlc-verify cmd estop estop`, then `mlc-verify http /state after-estop`.
  The reply has `ok: true`; `snapshot.bot.state` is `stopped`.
- **Pause and resume.** Launch `hunt`. Run `mlc-verify cmd pause pause`, `mlc-verify cmd resume resume`,
  then `mlc-verify http /state after-resume`. Both replies `ok: true`; state is `running`.
- **Resume blocked.** Launch `black_frame`. Run `mlc-verify cmd resume resume-blocked`.
  Reply has `ok: false` and `error: "safety rule active"`.

## Gotchas

- Read `/state` after a command; the reply alone is not proof the state changed.
- The helper accepts only commands in the contract; to prove `cmd-invalid`, use the unit test
  `tests/test_fake_bot.py::test_invalid_command_gets_error_reply` until the agent exposes commands.
