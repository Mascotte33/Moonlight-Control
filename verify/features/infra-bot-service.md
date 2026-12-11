# Bot service role

The `bot_service` Ansible role installs `moonlight-bot.service`, a systemd user unit that restarts a crashed
or hung bot and releases every input (firmware `X`) each time the bot stops, whatever the reason. It never
starts or enables the bot, never sets `live_mode`, and is not imported by `site.yml` until the bot sends
sd_notify.

## Sub-features

- `bot-service-unit`: `/etc/systemd/user/moonlight-bot.service` (root-owned) with `Type=notify`,
  `WatchdogSec`, `ExecStart`, `Restart=on-failure` and `StartLimitBurst`/`StartLimitIntervalSec`, all from
  `bot_service_*` variables. No `[Install]` section, so it is `static` and cannot be enabled.
- `bot-service-workdir`: `WorkingDirectory=` from `bot_service_working_directory`, left out when it is
  empty (the default). Laptops set it to the bot repo root `/home/<bot user>/Moonlight`, so the bot finds
  `data/templates/`. `bot_release` (see `infra-bot-release.md`) makes it a symlink to a pinned
  release.
- `bot-service-release`: `ExecStopPost` runs `/usr/local/libexec/moonlight-release-inputs
  /dev/moonlight-arduino`, a stdlib-only script that only ever writes `X`, and exits 0 on `OK`. Missing
  port exits 2, busy (flock held or `EBUSY`) exits 3, no reply in 2 s or a non-`OK` reply exits 4, each with
  a stderr message ending `inputs NOT released`.
- `bot-service-restart`: a crash or a watchdog timeout releases, then restarts; a crash loop stops after
  the start limit, releasing each time.
- `bot-service-guard`: an empty `bot_service_exec_start` or one mentioning `live` is refused before any
  change.
- `bot-service-idempotent`: a second run reports `changed=0`.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> bot_service.yml -e
  bot_service_exec_start=<bot command>`. The bot user defaults to `base_autologin_user`.
- On the machine, as the bot user: `systemctl --user start|stop|status moonlight-bot`;
  `journalctl -t moonlight-release-inputs _UID=$(id -u)` shows `released all inputs` after each stop.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers (no launch run is needed).

- **Install, stop, crash, watchdog, crash loop.** Run `verify/scripts/mlc-verify bot-service <name>`. It
  builds the `arduino-udev-image` (Ubuntu 24.04 with systemd), starts a lingering `bot` user manager and the
  firmware emulator on a pty, runs `bot_service.yml` twice and with a `live` ExecStart, then drives a fake
  sd_notify bot through stop, stop with journald frozen (`SIGSTOP`), crash, watchdog hang and crash loop.
  Evidence goes to `.verify-evidence/ansible-<ts>/<name>/`: `report.json` (recaps, unit, unit states,
  serial lines, unit journal, `release_journal`) and `summary.txt` (one `PASS`/`FAIL` line per check). All
  thirteen checks must `PASS`; `release script logs each release` needs one `release_journal` line per `X`.
- **Release script alone.** `uv run pytest -q infra/ansible/tests/test_bot_service_release.py` runs the
  script against `mlc-fake-arduino` and pty emulators: held keys released, only `X\n` written, missing,
  busy and silent ports each exit non-zero within 5 s.

## Gotchas

- `firmware_flash` (see `firmware-flash.md`) and `bot_release` stop the bot through this unit, so its
  `ExecStopPost` `X` runs before either touches the board or the code.
- The role reloads the bot user's manager only if it runs (`/run/user/<uid>/systemd/private`), through
  `runuser` and the private socket, so it does not need a user D-Bus.
- The bot user needs write access to the Leonardo (`dialout`, from `arduino_udev`), or every release exits 2.
- With `NotifyAccess=main`, only the bot's main process may send `READY=1` and `WATCHDOG=1`.
- The script pins 115200 baud: a 1200 baud open/close resets the Leonardo into its bootloader.
- When journald reads the release script's stdout only after the script has exited (busy journald, e.g. a
  core dump after a watchdog kill), it cannot read the script's cgroup and logs the line with no
  `_SYSTEMD_USER_UNIT`, so `journalctl --user -u moonlight-bot` misses it. `SYSLOG_IDENTIFIER` and `_UID`
  are always set; count releases with `-t moonlight-release-inputs`.
- A `WorkingDirectory` that does not exist fails the start with `status=200/CHDIR`; the container check uses
  inventory `localhost,`, outside `laptops`, so it gets the empty default and no such line.
