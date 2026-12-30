# Firmware serial protocol

The Leonardo firmware's line protocol as the bot uses it: one reply per line, release-all on `X`,
errors on malformed input. Emulated so it is testable without hardware.

## Sub-features

- `fw-ping` `P` replies `PONG`.
- `fw-hold-release` `D <combo>` holds keys, `X` releases everything.
- `fw-reject` unknown or malformed lines reply `ERR`.
- `fw-log-before-reply` the emulator appends `<line> -> <reply>` to its `--log` file before it sends the
  reply, so a confirmed command is always in the log.
- `fw-release-on-stop` every bot stop, crash or watchdog kill sends `X` through `moonlight-release-inputs`
  (see [Bot service role](./infra-bot-service.md)).
- `fw-release-before-flash` the flash script sends `X` and needs `OK` before the 1200-baud touch (see
  [Firmware flash script](./firmware-flash.md)).

## How to get to it (user POV)

- The bot writes lines to `/dev/moonlight-arduino`; here, `mlc-verify serial`.

## Driving it with mlc-verify

Preconditions:

- Any launched run (the emulator is started fresh per call); doctor passes.

- **Ping and release.** Run `mlc-verify serial firmware P "D shift+w" X Q`. Replies in order:
  `PONG`, `OK`, `OK`, `ERR`.
- **Bad mouse range.** Run `mlc-verify serial firmware-range "M 4001 0" "A -1 0"`. Both `ERR`.

- **Confirmed stop is in the log.** Run `mlc-verify cmd stop stop-log`, then at once
  `grep -c "X -> OK" /tmp/mlc-verify/<run_id>/firmware.log`. At least 1. The slow-log case is in
  `tests/test_fake_arduino.py`.

## Gotchas

- Held-key state and the 10 s watchdog are not visible over serial; they are proven by
  `tests/test_fake_arduino.py`. Hardware proof comes from the nightly HIL run.
