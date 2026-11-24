# Moonlight Control

Monitors, controls and automates the Moonlight bot (separate repo). Bots run on Linux workers (X11, Arduino),
2 now, up to 20; control plane is a Windows PC. Plan and risk register: docs/plan.md.
contract/ (state.v1, command.v1 schemas) is the only coupling to Moonlight.

## Hard rules (never break)
- The agent and dashboard NEVER send game input. All actions go through the bot's command socket.
- Every stop, pause or estop path must release all inputs (firmware `X`). Test it.
- `live_mode` is false in every automated run. Only the human turns it on, from the dashboard.
- Network services bind to 127.0.0.1 or the Tailscale IP only. Never 0.0.0.0.
- No secrets in the repo. Use Ansible Vault or repository secrets.
- Never skip, disable or weaken a test to get CI green.
- Contract changes (contract/) need a schema_version bump and the `safety-critical` label.

## Code
- No comments, except a `noqa`/type-ignore reason or a non-obvious external fact (protocol, hardware timing).
- One functionality per file (class, endpoint group, CLI command, role).
- Run everything you write; install and use any debugging tool; search before opening files. No new .md files unless asked.
- User-facing changes update `verify/features/` and are proven with `verify-moonlight-control` before the PR.
- Gates, each passing before the next: pre-production (unit, functional, integration, API, regression, config,
  input validation, error handling, security, authorization tests); deployment (build, migrations, env vars,
  health, smoke, dependencies); release (canary machine first, feature flags, error/API monitoring, rollback);
  post-release (logs, exceptions, performance, uptime, usage, DB monitoring, backup verification).

## Commands
`uv sync` · `uv run pytest -q` · `uv run ruff check . && uv run ruff format --check .` ·
`uv run mlc-fake-bot --scenario hunt` + `uv run mlc-agent` · `uv run mlc-fake-arduino`

## Workflow
- Read docs/lessons.md first; never repeat a recorded mistake. Plan non-trivial work.
- One small issue per PR; tests come with the code; every bug becomes a regression test.
- Labels: `agent-ready` queue; `safety-critical` (safety, firmware, input path, auth, network, contract,
  machine-changing Ansible); `needs-human` only after two disagreements, 3 failed fix rounds, or live mode.
- Every PR gets CI, the functional tester and a review by the other model; it merges when all pass.

## Agents (.claude/agents/)
Lead (Sonnet) orchestrates from Windows Task Scheduler; builders run in WSL worktrees (Opus on
`safety-critical`, Sonnet otherwise). Tester and reviewer run in Actions after green CI. Machine operator
works `machine` issues; auditor runs weekly (cloud, Sun 08:00 Warsaw); retro-writer on findings.
Effort is medium at most (retro low). Session titles start with `[mlc:<role>]`.
Status panel: https://claude.ai/artifact/1VSJVeSicfCfse3Qt1RRpy

## Cost
- Automate first: a script or timer beats an agent; a task repeated at 3 (`repeats.json`, branch `agent-data`) becomes an
  `automate` issue.
- Read only what the task needs, once. AI jobs run only on green CI, never on drafts; a newer push cancels
  them; fix rounds review only new commits; CI agents have `--max-turns`.
- CLAUDE.md changes at most weekly, by the auditor.

## Self-improvement
Merged PRs get a metrics row (`metrics.jsonl`, branch `agent-data`). Rows with findings get one lesson from
`retro-writer` using the `retro` skill (prevention: test > skill step > rule). Weekly the auditor runs `self-audit` and
`maintain-verification-skill` and folds lessons into CLAUDE.md in one `self-improvement` PR. An improvement may never weaken a test, a hard rule or a safety check.
