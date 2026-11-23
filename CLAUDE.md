# Moonlight Control — rules for agents

Remote monitoring, control and automation for the Moonlight bot (separate repo).
Bot runs bare metal on a Linux Mint 22.3 Cinnamon laptop (X11); the PC is Windows + WSL2.
Full plan and risk register: docs/plan.md.

## Hard rules (never break)
- The agent and dashboard NEVER send game input. All actions go through the bot's command socket.
- Every stop, pause or estop path must release all inputs (firmware `X`). Test it.
- `live_mode` is false in every automated run. Only the human turns it on, from the dashboard.
- Network services bind to 127.0.0.1 or the Tailscale IP only. Never 0.0.0.0.
- No secrets in the repo. Use Ansible Vault or repository secrets.
- Never skip, disable or weaken a test to get CI green.
- Contract changes (contract/) need a schema_version bump and the `needs-human` label.

## Commands
- Install: `uv sync`
- Tests: `uv run pytest -q`
- Lint/format: `uv run ruff check . && uv run ruff format --check .`
- Fake stack: `uv run mlc-fake-bot --scenario hunt` then `uv run mlc-agent`
- Fake Arduino: `uv run mlc-fake-arduino` (prints a pty path)

## Layout
- contract/ — JSON Schemas (state.v1, command.v1), the only coupling to Moonlight
- src/mlc/sim/ — fake bot (scenarios: hunt, low_hp, stuck, black_frame, arduino_lost) and firmware emulator
- src/mlc/agent/ — FastAPI agent for the laptop
- dashboard/ — React + Vite + TS (phase 4)
- infra/ansible/ — laptop automation (phase 1+)

## Workflow
- Start every session by reading docs/lessons.md. Do not repeat a recorded mistake.
- One issue per PR, small. Plan first for anything non-trivial.
- Tests come with the code; every bug found becomes a regression test.
- Labels: `agent-ready` (queue), `needs-human` (safety, firmware, input path, auth, network, laptop-changing Ansible).
- Every PR gets: CI, the functional testing agent, and an independent review by a different model (see .github/workflows).

## Self-improvement
- After every merged PR run the `retro` skill: log metrics, turn each finding into a lesson plus a
  prevention (test > skill step > CLAUDE.md rule).
- Weekly, run the `self-audit` skill: risk coverage, worst metric, instruction and skill health.
- Improvements go through normal PRs labelled `self-improvement`, reviewed like any other code.
- An improvement may never weaken a test, a hard rule or a safety check.
