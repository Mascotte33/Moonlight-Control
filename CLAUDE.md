# Moonlight Control — rules for agents

Remote monitoring, control and automation for the Moonlight bot (separate repo).
Bots run bare metal on Linux Mint 22.3 Cinnamon laptops (X11): 2 now, up to 20. The PC is Windows + WSL2.
Full plan and risk register: docs/plan.md.

## Hard rules (never break)
- The agent and dashboard NEVER send game input. All actions go through the bot's command socket.
- Every stop, pause or estop path must release all inputs (firmware `X`). Test it.
- `live_mode` is false in every automated run. Only the human turns it on, from the dashboard.
- Network services bind to 127.0.0.1 or the Tailscale IP only. Never 0.0.0.0.
- No secrets in the repo. Use Ansible Vault or repository secrets.
- Never skip, disable or weaken a test to get CI green.
- Contract changes (contract/) need a schema_version bump and the `needs-human` label.

## Code rules
- No comments in code. Allowed only where code cannot say it: a `noqa`/type-ignore with its reason,
  or a non-obvious external fact (protocol quirk, hardware timing). Names and tests explain the rest.
- One functionality per file: one class, one endpoint group, one CLI command or one role per file.
- Run the code yourself. Install and use whatever debugging tools you need (debuggers, strace, tcpdump,
  py-spy, Playwright). Never hand over code you have not executed.
- Do not create .md files unless the user or a skill asks for them.
- Every user-facing change updates the feature map in `.claude/skills/verify-moonlight-control/features/`
  and is proven with `verify-moonlight-control` before the PR. Weekly: `maintain-verification-skill`.

## Testing gates (a gate must pass before the next stage)
- Pre-production: unit, functional, integration, API, regression, configuration, input validation,
  error handling, security, permission/authorization tests.
- Deployment: build verification, database migrations, environment variable checks, health checks,
  smoke tests, dependency checks.
- Release: staged rollout (canary machine first), feature flags, error and API-response monitoring,
  rollback strategy.
- Post-release: logging, exception tracking, performance, uptime, user-interaction, database
  monitoring, backup verification.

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
