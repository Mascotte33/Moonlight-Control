# Firmware serial protocol

The Leonardo firmware's line protocol as the bot uses it: one reply per line, release-all on `X`,
errors on malformed input. Emulated so it is testable without hardware.

## Sub-features

- `fw-ping` `P` replies `PONG`.
- `fw-hold-release` `D <combo>` holds keys, `X` releases everything.
- `fw-reject` unknown or malformed lines reply `ERR`.
- `fw-release-on-stop` every bot stop, crash or watchdog kill sends `X` through `moonlight-release-inputs`
  (see [Bot service role](./infra-bot-service.md)).
- `fw-bootloader-touch` setting the port to 1200 baud resets the board into its bootloader, which shows
  up as a new serial port for about 8 s; `mlc-fake-arduino --bootloader <path>` emulates it, and
  [Firmware flash role](./firmware-flash.md) uses it.

## How to get to it (user POV)

- The bot writes lines to `/dev/moonlight-arduino`; here, `mlc-verify serial`.

## Driving it with mlc-verify

Preconditions:

- Any launched run (the emulator is started fresh per call); doctor passes.

- **Ping and release.** Run `mlc-verify serial firmware P "D shift+w" X Q`. Replies in order:
  `PONG`, `OK`, `OK`, `ERR`.
- **Bad mouse range.** Run `mlc-verify serial firmware-range "M 4001 0" "A -1 0"`. Both `ERR`.

## Gotchas

- Held-key state and the 10 s watchdog are not visible over serial; they are proven by
  `tests/test_fake_arduino.py`. Hardware proof comes from the nightly HIL run.
