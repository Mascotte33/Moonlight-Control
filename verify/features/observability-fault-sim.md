# Fault simulation

`mlc-fault-sim` proves that the alerts reach the phone. It starts the fake Arduino, the fake bot and the agent and
`mlc-hub`, runs Prometheus and Alertmanager from `infra/observability/compose.yml`, and puts one fault after another on the bot. For
each it waits for the alert in Prometheus and for the hub's push at a fake push service, then removes the fault and waits
for the resolve. Nothing touches a real bot, a real phone or the game.

## Sub-features

- `fault-sim-faults`: `bot-stopped` (`stop` command, `MlcBotStopped`), `bot-error` (`MlcBotError`), `bot-stale` (bot
  process frozen, `MlcBotStale`), `safety-trip` (`black_frame`, `MlcSafetyTripped`), `agent-killed` (`MlcAgentDown`).
- `fault-sim-deadline`: each alert must fire within its rule's `for` plus 60 s and resolve within 60 s. A failed wait
  exits 1 and names the alert, for example `FAIL MlcBotStopped did not fire within 120 s`.
  Any other error, such as an agent that does not answer, also exits 1 and still writes `fault-sim.json`.
- `fault-sim-release`: stop, error and safety trip must send `X` to the fake Arduino, and so must the bot's exit.
  The fake bot releases on SIGTERM, Ctrl-C and a crash too.
- `fault-sim-live-mode`: exits 2 with `refused` when `MLC_LIVE_MODE` is set to anything but `false`, or when the bot
  does not report `live_mode` false. The bot is checked again before every fault.
- `fault-sim-teardown`: removes its containers, volumes and processes, also after a failure, Ctrl-C (exit 130) or
  SIGTERM (exit 143). Anything left behind makes the run fail.
- `fault-sim-isolation`: free 127.0.0.1 ports and its own compose project, so it can run beside the real stack.
  `MLC_*` settings of the shell, such as a real agent token, are not passed on.

## How to get to it (user POV)

- `uv run mlc-fault-sim` from a checkout with Docker running; about 9 minutes for all five faults.
- `--fault <name>` runs one fault and can be repeated. `--out <dir>` keeps `fault-sim.json` and the logs.
- CI job `fault-sim` runs all five on every ready PR and uploads the report.
- `mlc-fake-bot --fault-file <path>`: while the file exists, its text (`error` or a safety rule) is the active fault.
  After it is removed the bot waits for `resume`.

## Driving it with mlc-verify

- `mlc-verify fault-sim <name> [fault]...` runs the simulation and saves the report and logs as evidence. No launch
  is needed.
- `uv run pytest -q tests/test_fault_sim.py tests/test_fake_bot_faults.py` covers refusals, failed waits, teardown and
  the release on every exit path without Docker.

## Gotchas

- Rules, scrape interval and `for` are the real ones. Only Alertmanager's group wait and interval are cut to 1 s.
- Without the Docker compose plugin (the CI VM) compose runs from the pinned `docker:cli` image.
- The containers use the host network, because the agent listens on 127.0.0.1 only.
