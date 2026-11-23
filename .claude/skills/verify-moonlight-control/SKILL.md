---
name: verify-moonlight-control
description: Drive Moonlight Control the way its users do (agent HTTP API, bot command socket, firmware serial protocol) against the fake bot and firmware emulator, and capture evidence. Use to prove any behaviour change before a PR, and in the functional testing agent.
---

# Verify Moonlight Control

Surfaces: the agent HTTP API (primary), the bot command socket (ZeroMQ REQ/REP, contract command.v1),
and the Leonardo firmware serial protocol (emulated). The dashboard (phase 4) is not built yet; add a
browser harness here when it lands. Everything runs against simulators: no game, machine or Arduino.

All commands run from the repo root. The helper is `.claude/skills/verify-moonlight-control/scripts/mlc-verify`
(executable, runs itself through `uv`). Below it is written as `mlc-verify`.

## Launch

1. `uv sync`
2. `mlc-verify launch [scenario]` starts the fake bot and the agent in an isolated run directory
   under `/tmp/mlc-verify/<run_id>` on a free port bound to 127.0.0.1. Scenarios: `hunt` (default),
   `low_hp`, `stuck`, `black_frame`, `arduino_lost`.
3. Ready when it prints `ready run=<id> agent=http://127.0.0.1:<port>`. It refuses to start while
   another run is live.

## Doctor

`mlc-verify doctor` (read-only): both processes alive, the agent answers `/health` with `bot: ok` on
this run's port, and the state file is schema v1 and under 5 s old. Exit 0 only if all pass. Run it
before the first drive and after anything surprising.

## Drive

- `mlc-verify http <path> <name>`: GET from the agent (`/health`, `/state`).
- `mlc-verify cmd <command> <name>`: send a command.v1 to the bot (`pause`, `resume`, `stop`, `estop`,
  `get_snapshot`, `heartbeat`, `reload_config`) and print the reply.
- `mlc-verify serial <name> <line>...`: start a fresh firmware emulator, send each line, record replies.

Feature recipes: [features/README.md](features/README.md).

## Evidence

Every drive writes `<name>.json` to `.verify-evidence/<run_id>/` (gitignored), holding the request and
the response. Proof standards: use the real user path (HTTP, command socket, serial line), never
internal setters; capture the action and the resulting state (e.g. `estop` reply plus a later
`/state` showing `stopped`); attach the evidence folder to the PR comment.

## Cleanup

`mlc-verify cleanup` kills only the process groups this run started, deletes the run directory and
keeps `.verify-evidence/<run_id>/`. Run it after every run, including failed ones.
