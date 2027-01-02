# Nightly HIL run

A scheduled GitHub Actions run (`.github/workflows/nightly-hil.yml`) on the self-hosted runner labelled
`self-hosted, linux, moonlight`. It starts the agent on 127.0.0.1, asserts `live_mode` is false, checks the
machine preconditions and talks to the attached Arduino with `mlc-hil-smoke`, which only ever sends `P`,
a malformed probe and `X` (release all). It never sends game input.

## Sub-features

- `hil-live-mode-off` `MLC_LIVE_MODE` must be exactly `false` and the agent must not report a bot in live
  mode; otherwise the serial port is never opened.
- `hil-preflight` port `/dev/moonlight-arduino` is a character device, ModemManager is not active, an
  unlocked X11 session exists (bot not blind).
- `hil-port-free` before the port is opened, `arduino_port_free` looks for a process that has it open (`/proc/*/fd`),
  then reads the use count of the tty driver's kernel module, which also counts processes of other users. It then
  opens the port once without writing, records the count of its own open (`use_count`, must be above 0), closes it and
  waits up to 2 s for the count to return to 0. After the second open the count must equal the recorded one and no other
  process may have the port in `/proc`. Nothing is written unless all of this passes, so a bot that opens the port
  around our own open gets no byte.
- `hil-not-tested` a port in use gives `not tested: port in use`; no usable answer gives `not tested: cannot tell
  whether the port is in use`. Exit code 3 (0 is a pass, 1 a failure), `not_tested` in `hil-smoke.json`, and in the
  workflow the red step is `Arduino not tested, port in use or not provably free`, not the firmware smoke.
- `hil-every-failure` exit code 3 is used only when the port is the only problem. With another failed check (ModemManager
  active, screen locked) the exit code is 1, the firmware smoke step is red, and the log has both the `FAIL` and the
  `NOT TESTED` lines.
- `hil-firmware-smoke` `X`→`OK`, `P`→`PONG`, `Q`→`ERR`, `X`→`OK`; any failure stops the run and still sends
  a final `X`.
- `hil-stale-reply` bytes already waiting on the port are discarded before every command, and the first
  command waits 0.2 s of quiet first, so a stale `OK` cannot shift every reply by one. The discard stops
  after 1 s of noise and never blocks the write, so `X` still goes out.
- `hil-release-on-exit` every exit path (normal, exception, Ctrl-C, SIGTERM) sends `X` before the port
  closes; the interrupt is re-raised after the release, so the run still fails.
- `hil-dashboard-served` after the firmware smoke, `python -m mlc.hil.dashboard_check` checks that the
  running agent serves the dashboard with its E-STOP button and assets; a failure fails the run.
- `hil-loopback-only` the smoke refuses an agent URL that is not 127.0.0.1.
- `hil-logs` evidence `hil-smoke.json`, agent log and journal are uploaded as `nightly-hil-logs` on failure
  or cancellation (timeout included); an empty upload fails the step.
- `hil-report-required` a missing, empty or malformed `hil-smoke.json` (`{}`, `[]`, missing `ok`,
  `released`, `checks` or `firmware`, or no checks) fails the run (step `Require smoke report`: `test -s`
  then `python -m mlc.hil.report_check`, runs on every path), so a serial open error cannot pass silently.
- `hil-pinned-actions` every `uses:` is pinned to a full 40-character commit SHA; the tag is kept as a
  trailing comment for Dependabot.

## How to get to it (user POV)

- GitHub → Actions → Nightly HIL → Run workflow, or wait for the 01:30 UTC schedule.
- On a machine: `MLC_LIVE_MODE=false uv run mlc-hil-smoke --out /tmp/hil` with the agent running.

## Driving it with mlc-verify

Preconditions:

- A launched run (`mlc-verify launch`); doctor passes. No Arduino needed: the emulator pty stands in.

- **Smoke against the emulator.** `mlc-verify hil hil-smoke` (fresh emulator pty, this run's agent,
  `MLC_LIVE_MODE=false`). `exit=0`; `hil-smoke.json` shows replies `OK PONG ERR OK` and `released: true`.
- **Port in use.** `mlc-verify hil-busy hil-busy` (another process holds the pty). The smoke prints `exit=3`,
  `NOT TESTED arduino_port_free: port in use` and the holder's pid; `bytes received on the port: b''`. The desktop (`systemctl`, `loginctl`) is stubbed as healthy.
- **Port in use and screen locked.** `mlc-verify hil-busy hil-busy-locked yes`. The smoke prints `exit=1`,
  `FAIL screen_unlocked` and `NOT TESTED arduino_port_free: port in use`; `bytes received on the port: b''`.
- **Bot opens around our own open.** No emulator has a driver use count, so this is proven by
  `uv run pytest -q tests/test_hil_port_usage.py -k around_our_own_open`, with a simulated count.
- **Live mode refused.** `mlc-verify hil hil-live-on true`. `exit=1`, `FAIL live_mode_off`, `firmware`
  is empty.
- **Dashboard smoke.** `uv run python -m mlc.hil.dashboard_check <run agent url>` exits 0; against a
  port with no agent it exits 1.
- **Loopback only.** `mlc-verify hil hil-loopback false http://0.0.0.0:8787`. `exit=1` with
  `agent must be on 127.0.0.1` before any check.
- **Stale reply discarded.** Open a pty, start `mlc-hil-smoke --port <pty>` (token and
  `MLC_LIVE_MODE=false` set), wait until the slave is raw (`ECHO` cleared), write `OK\r\n` on the master,
  then answer with `FirmwareEmulator`. Replies are `OK PONG ERR OK`, `released: True`, exit 0. On main
  the same run prints `> P < OK (want PONG)`, `> X < PONG (want OK)`, `released: False`.
- **Workflow lint.** `uv run actionlint .github/workflows/nightly-hil.yml` exits 0.
- **Missing report fails.** After `hil-loopback` (no report written), the `Require smoke report` command
  `test -s <out>/hil-smoke.json` exits 1; after `hil-smoke` it exits 0.
- **Empty report fails.** `uv run python -m mlc.hil.report_check <file>` exits 0 on the `hil-smoke`
  report and 1 on a file holding `{}` or `[]` (which `test -s` alone lets through).
- **Release on signal.** Open a pty with nothing answering, start
  `MLC_LIVE_MODE=false uv run mlc-hil-smoke --port <pty> --agent <run agent> --out <dir> --timeout 5
  --skip-session-checks`, wait for the first `X` on the master side, then send SIGTERM (or SIGINT). The
  master reads `X\nX\n`: the second `X` is the release sent after the signal. Exit is 1 with
  `TerminatedError: signal 15` (130 with `KeyboardInterrupt` for SIGINT).
- **Pinned actions.** `grep -E 'uses: ' .github/workflows/nightly-hil.yml` shows only `@<40 hex>` refs.

## Gotchas

- `--skip-session-checks` is for emulator runs only; the workflow never passes it and a test pins that.
- After a signal the release `X` still waits up to `--timeout` (default 2 s) for `OK`; keep it well under
  the runner's cancel grace period so the release is not cut off by SIGKILL.
- The port is opened at 115200: 1200 baud resets a Leonardo into its bootloader.
- Held-key state is not visible over serial; a passing `X`→`OK` proves the firmware accepted release-all,
  while the release logic itself is proven by `tests/test_fake_arduino.py`, which the workflow also runs.
- The run is red when the bot holds the port (not tested) or the screen is locked (failed).
- Another open port of the same driver (a second `ttyACM`) also counts as in use; a driver built into the kernel has
  no use count, so the result is `cannot tell`.
- A bot that opens the port after the last check, during the smoke itself (about a second), is not detected.
- The port is opened twice per run; both opens set 115200, so neither resets the Leonardo.
- `--skip-session-checks` skips the port check only for a pty (`/dev/pts/`), never for a real port.
