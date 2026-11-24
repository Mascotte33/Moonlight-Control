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
- `hil-firmware-smoke` `X`→`OK`, `P`→`PONG`, `Q`→`ERR`, `X`→`OK`; any failure stops the run and still sends
  a final `X`.
- `hil-loopback-only` the smoke refuses an agent URL that is not 127.0.0.1.
- `hil-logs` evidence `hil-smoke.json`, agent log and journal are uploaded as `nightly-hil-logs` on failure
  or cancellation (timeout included); an empty upload fails the step.
- `hil-report-required` a missing or empty `hil-smoke.json` fails the run (step `Require smoke report`,
  runs on every path), so a serial open error cannot pass silently.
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
- **Live mode refused.** `mlc-verify hil hil-live-on true`. `exit=1`, `FAIL live_mode_off`, `firmware`
  is empty.
- **Loopback only.** `mlc-verify hil hil-loopback false http://0.0.0.0:8787`. `exit=1` with
  `agent must be on 127.0.0.1` before any check.
- **Workflow lint.** `uv run actionlint .github/workflows/nightly-hil.yml` exits 0.
- **Missing report fails.** After `hil-loopback` (no report written), the `Require smoke report` command
  `test -s <out>/hil-smoke.json` exits 1; after `hil-smoke` it exits 0.
- **Pinned actions.** `grep -E 'uses: ' .github/workflows/nightly-hil.yml` shows only `@<40 hex>` refs.

## Gotchas

- `--skip-session-checks` is for emulator runs only; the workflow never passes it and a test pins that.
- The port is opened at 115200: 1200 baud resets a Leonardo into its bootloader.
- Held-key state is not visible over serial; a passing `X`→`OK` proves the firmware accepted release-all,
  while the release logic itself is proven by `tests/test_fake_arduino.py`, which the workflow also runs.
- The run fails when the bot already holds the port or the screen is locked; that is the risk being caught.
