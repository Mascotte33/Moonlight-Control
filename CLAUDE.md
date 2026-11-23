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
- Contract changes (contract/) need a schema_version bump and the `safety-critical` label.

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
- Labels: `agent-ready` (queue), `safety-critical` (safety, firmware, input path, auth, network, contract, laptop-changing
  Ansible: stronger models review it), `needs-human` (escalation only: two disagreements, 3 failed fix rounds, live mode).
- PRs merge automatically when CI, the functional tester and the reviewer all pass. Humans are not a merge gate.
- Every PR gets: CI, the functional testing agent, and an independent review by a different model (see .github/workflows).

## Agent team (.claude/agents/)
Lead (Sonnet, scheduled) plans issues, starts builders (Opus, one cloud session per issue), merges green low-risk PRs.
Tester and reviewer run in GitHub Actions after CI passes (Sonnet; Opus/Fable on `safety-critical` PRs).
Laptop operator (Opus) works `laptop` issues via Remote Control. Weekly auditor (Fable). Retro writer (Haiku).
Effort: builder, operator, reviewer, auditor high; Lead and tester medium (tester high on safety); retro low.
Session titles start with `[mlc:<role>]`. The Lead writes the status panel each run:
https://claude.ai/artifact/1VSJVeSicfCfse3Qt1RRpy

## Cost rules
- Automate first: anything a script, cron job, systemd timer or small program can do cheaply is done
  that way, not by an agent. Agents record each repeated task in `repeats.json` (branch `agent-data`);
  at 3 repeats the Lead opens an `automate` issue to replace it with code.
- Read only what the task needs; never re-read a file you already have; search before opening.
- Routine data work (metrics, labels, digests, nightly checks) is scripts, not agents.
- AI jobs run only after CI is green, never on drafts, and are cancelled by a newer push.
- Fix rounds review only the new commits. CI agents have a `--max-turns` cap.
- CLAUDE.md changes at most once a week, by the auditor, so cached instructions stay valid.

## Self-improvement
- Merged PRs get a metrics row from the `Retro data` workflow (branch `agent-data`, `metrics.jsonl`).
- Only rows with findings get a lesson, written by `retro-writer` using the `retro` skill. Prevention: test > skill step > rule.
- Weekly, the auditor runs `self-audit` and `maintain-verification-skill` and folds lessons into CLAUDE.md in one
  `self-improvement` PR.
- An improvement may never weaken a test, a hard rule or a safety check.
