# Firmware flash role

The `firmware_flash` Ansible role flashes a pinned Moonlight firmware `.hex` from the PC onto a laptop's
Leonardo. It stops the bot through `moonlight-bot.service` (whose `ExecStopPost` sends `X`), sends its own
`X` and needs `OK`, and only then resets the board into its bootloader. It never starts the bot, never sets
`live_mode`, flashes one machine at a time (`serial: 1`, stops at the first failure), and is not imported by
`site.yml`.

## Sub-features

- `fw-flash-guard`: no `-e target`, no `-e firmware_hex`, no or malformed `-e firmware_sha256`, a hex
  that is missing, empty or not matching the pinned sha256 on the PC, or no avrdude on the machine fails
  before any change (bot still running, no `X`, nothing copied). The script on the machine checks the
  sha256 again and refuses before `X` on a mismatch.
- `fw-flash-stop`: the role stops `moonlight-bot` and fails if it is still `active`, `activating`,
  `deactivating` or `reloading`; nothing reaches the board.
- `fw-flash-busy`: `/usr/local/libexec/moonlight-firmware-flash` takes the port's flock first; if another
  process holds it, it exits 3 with `refused: ... busy (flock held); nothing flashed`, before `X`. A firmware
  that does not answer `OK` to `X` exits 4, also before the touch. A missing port exits 2.
- `fw-flash-run`: the hex is copied to `/var/lib/moonlight-firmware/moonlight.hex`, then: `X` -> `OK`, the
  1200-baud touch, a new `/dev/ttyACM*` within 8 s (a port that vanished and came back with the same name
  counts), `avrdude -p atmega32u4 -c avr109 -P <bootloader> -b 57600 -D -U flash:w:<hex>:i`, then
  `/dev/moonlight-arduino` must answer `P` with `PONG` within 20 s. Success prints the hex sha256.
- `fw-flash-not-verified`: any failure from the touch on exits non-zero with `firmware NOT verified`: no
  bootloader port (5), avrdude failed (6), the port never came back (7), it came back without `PONG` (8). The
  bot is left stopped.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> firmware_flash.yml -e
  target=<host or group> -e firmware_hex=<path to the pinned .hex> -e firmware_sha256=<its sha256>`.
  `target` is required (a guard play on the PC refuses an empty or missing one before any machine is
  touched): flash one canary machine first.
- Then on the machine, as the bot user: `systemctl --user start moonlight-bot`.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers (no launch run is needed).

- **Refuse, flash, not verified.** Run `verify/scripts/mlc-verify firmware-flash <name>`. It builds the
  `arduino-udev-image`, installs `bot_service` with the fake sd_notify bot and the firmware emulator (which
  makes `ttyACM9` appear for 8 s on a 1200-baud touch), stubs avrdude, then with the bot running each time:
  a missing hex, a busy port (flock held), an ok flash, a failing avrdude, and an avrdude that removes the
  port. Evidence goes to `.verify-evidence/ansible-<ts>/<name>/`: `report.json` (each run's rc, last task,
  serial lines, avrdude argv, bot state) and `summary.txt` (one `PASS`/`FAIL` line per check). All must
  `PASS`.
- **Logic and role shape.** `uv run pytest -q infra/ansible/tests/test_firmware_flash_role.py` runs the stop
  and flash tasks through `ansible-playbook` against `mlc-fake-arduino --bootloader` with `runuser` and
  avrdude stubbed: ok, busy port, bot that does not stop, no `OK` to `X`, no bootloader, avrdude fails, no
  `PONG` after the flash, port never returns, missing hex.

## Gotchas

- A busy port is found after the bot is stopped (the bot may hold the port itself), so the bot is left
  stopped and its `ExecStopPost` `X` may also have failed busy. Find the holder with `fuser
  /dev/moonlight-arduino`.
- avrdude must be installed on the machine (`sudo apt install avrdude`); the role refuses without it.
- The bootloader port is a new `ttyACM*` with product id `0036`, so `/dev/moonlight-arduino` (product
  `8036`) disappears during the flash; `arduino_udev` already hides vendor `2341`/`2a03` from ModemManager.
- The fake firmware and the container never prove the real bootloader timing; the nightly HIL run does not
  flash. The first real flash should be one canary machine with `-e target=<host>`.
