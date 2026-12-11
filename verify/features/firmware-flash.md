# Firmware flash script

`moonlight-firmware-flash.py` (in `infra/ansible/roles/firmware_flash/files/`) flashes a Moonlight
firmware `.hex` onto a machine's Leonardo without leaving inputs held. No Ansible wires it yet (#292 is
the script part of #279).

## Sub-features

- `fw-flash-guard`: a missing hex (exit 2), a missing port (2), a port whose flock is held (3, `busy (flock
  held)`) or a timeout that is not a finite number above 0 (2) refuses before any change: `moonlight-bot`
  is not stopped, nothing reaches the board.
- `fw-flash-stop`: `systemctl --user stop moonlight-bot`, then `is-active` must say `inactive` or `failed`.
  Otherwise (or the stop fails) it exits 9, `moonlight-bot did not stop ...; nothing flashed`, before `X`.
- `fw-flash-release`: `X` must answer `OK` before the touch; otherwise it exits 4 and the bot stays stopped.
- `fw-flash-run`: 1200-baud touch, a new port matching `--bootloader-glob` (default `/dev/ttyACM*`; a port
  that vanished and came back counts) within 8 s, `avrdude -p atmega32u4 -c avr109 -P <bootloader> -b 57600
  -D -U flash:w:<hex>:i`, then `--port` must answer `P` with `PONG` within 20 s. Then it starts
  `moonlight-bot` and exits 0 (10 if the start fails).
- `fw-flash-not-verified`: any failure from the touch on prints `firmware NOT verified; moonlight-bot left
  stopped` and exits non-zero: no bootloader port (5), avrdude failed or missing (6), the port never came
  back (7), it came back without `PONG` (8). The bot is not started.
- `fw-flash-sim`: `mlc-fake-arduino --bootloader <path>` makes `<path>` (a link to its pty) appear for 8 s
  when the port is set to 1200 baud, and releases every input on that reset.

## How to get to it (user POV)

- On the machine, as the bot user: `/usr/bin/python3 moonlight-firmware-flash.py --hex <path> [--port
  /dev/moonlight-arduino]`. Other options: `--systemctl`, `--avrdude`, `--bootloader-glob`,
  `--bootloader-timeout`, `--return-timeout`, `--reply-timeout`.

## Driving it with mlc-verify

Preconditions:

- `uv sync` only; no launched run is needed.

- **Ok, refusals, not verified.** Run `verify/scripts/mlc-verify firmware-flash <name>`. Against `mlc-fake-arduino
  --bootloader` with systemctl and avrdude stubbed it runs: ok, missing hex, busy port, bot that does not
  stop, no `PONG` after the flash, port never returns, avrdude fails. Evidence goes to
  `.verify-evidence/flash-<ts>/<name>/`: `report.json` (each case's exit, stderr, systemctl verbs, avrdude
  argv, serial lines) and `summary.txt` (one `PASS`/`FAIL` per case). All must `PASS`.
- **Unit tests.** `uv run pytest -q tests/test_firmware_flash_script.py tests/test_leonardo_bootloader.py`.

## Gotchas

- The busy check runs before the stop, so a bot that itself holds the port's flock while running makes
  every flash refuse with exit 3. Find the holder with `fuser /dev/moonlight-arduino`.
- The bootloader port is a new `ttyACM*` (product `0036`), so `/dev/moonlight-arduino` (product `8036`)
  disappears during the flash; `arduino_udev` already hides vendor `2341`/`2a03` from ModemManager.
- The fake never proves real bootloader timing; the first real flash should be one canary machine.
