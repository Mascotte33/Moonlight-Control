# Moonlight Control

Monitor, control and fully automate the [Moonlight](https://github.com/Mascotte33/Moonlight) bot
running on a Linux machine, from a Windows PC, over Tailscale.

Status: **phase 1 (machine hardening) complete, phase 2 not started**. See [docs/plan.md](docs/plan.md) and the [phase reports](#phase-reports).

## Quick start (no game, no hardware)

```bash
uv sync
uv run pytest -q                       # contract, simulators, agent, ZeroMQ end-to-end
uv run mlc-fake-bot --scenario hunt &  # publishes state over ZeroMQ + state.json
uv run mlc-agent &                     # http://127.0.0.1:8787/health and /state
```

## What is here
| Path | What |
| --- | --- |
| `contract/` | Versioned JSON Schemas shared with the Moonlight bot |
| `src/mlc/sim/fake_bot.py` | Fake bot with scenarios: hunt, low_hp, stuck, black_frame, arduino_lost |
| `src/mlc/sim/fake_arduino.py` | Emulator of the Leonardo firmware protocol, watchdog and kill switch |
| `src/mlc/agent/` | Machine agent (skeleton; full API in phase 3) |
| `.github/workflows/` | CI, functional testing agent, independent review (Claude Sonnet 5.5, high effort) |

## Required repository secret
`CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`, uses your Claude subscription, no API key), used by the functional testing agent and the independent reviewer workflows.

## Phase reports
The project is an experiment: can a team of AI agents build, test and ship it with a human only deciding?
One report per phase, same sections, so phases can be compared. Data: `metrics.jsonl` (branch `agent-data`, one row per merged PR),
`scripts/agents/agent-tokens.py`, `docs/lessons.md`, the process changes log in `docs/plan.md`.

### Phase 1: machine hardening (23 Nov to 1 Dec 2026)
**Scope.** Ansible base role (X11, LightDM autologin, no blanking), udev and ModemManager, Tailscale, self-hosted runner, nightly hardware-in-the-loop test.
In parallel the agent process itself was built, because nothing moves fast without it. 11 of 11 issues closed.

**Process built in this phase.**
- Agents report to the Lead through an inbox. The postman (Task Scheduler, no model) runs fix rounds, merges green PRs and pauses at usage limits.
- One place decides verdict freshness (#97) and which AI step runs (#96). Escalation policy is separate from postman I/O (#98).
- CI runs once per PR, when it turns ready (#103). pr-metrics ignores skipped draft runs (#106).
- Agent scripts use REST and always start in `Ubuntu-24.04`, never the game distro (#99).
- Watchdog for a dead postman (#110).

**Results (65 merged PRs).**
| Metric | Value |
| --- | --- |
| PRs with green CI on the first run | 80% (52 of 65) |
| Fix rounds per PR | 3.4 average, 219 total |
| Worst days | 28-29 Nov: 6.0 and 9.0 rounds per PR (agents were building their own pipeline) |
| Since 30 Nov (17 PRs) | about 2 rounds per PR, every PR green on the first run |
| Lessons recorded | 5 |

| Day | PRs | Fix rounds | Green first | Blocking findings | Functional FAIL |
| --- | --- | --- | --- | --- | --- |
| 23 Nov | 2 | 8 | 0 of 2 | 5 | 0 |
| 24 Nov | 26 | 81 | 24 of 26 | 217 | 7 |
| 25 Nov | 11 | 39 | 7 of 11 | 13 | 6 |
| 26 Nov | 3 | 5 | 2 of 3 | 1 | 2 |
| 28 Nov | 2 | 12 | 0 of 2 | 3 | 7 |
| 29 Nov | 4 | 36 | 2 of 4 | 24 | 10 |
| 30 Nov | 12 | 25 | 12 of 12 | 2 | 2 |
| 1 Dec | 5 | 13 | 5 of 5 | 2 | 0 |

**Cost per agent**, as API list-price equivalent (not a subscription bill). Local agents: transcript tokens times Opus 5.5 / Sonnet 5.5 price. Tester and reviewer: CI logs. Total about $191.62.

```mermaid
pie title Cost per agent, phase 1 (USD)
    "Chats and other sessions (incl. Lead chats)" : 124.66
    "Builder" : 37.03
    "Subagents" : 4.50
    "Lead (scheduled)" : 3.98
    "Functional tester (CI)" : 10.99
    "Reviewer (CI)" : 10.46
```

| Agent | Total | Input | Output | Cache write | Cache read | Runs | Per run | Context at start |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Chats and other sessions (incl. Lead chats) | $124.66 | $0.02 | $20.41 | $43.21 | $61.02 | 16 | $7.79 | 80k tokens |
| Builder | $37.03 | $0.17 | $9.30 | $13.46 | $14.10 | 18 | $2.06 | 24k tokens |
| Subagents | $4.50 | $0.00 | $1.09 | $2.06 | $1.35 | 10 | $0.45 | 47k tokens |
| Lead (scheduled) | $3.98 | $0.00 | $0.95 | $2.39 | $0.64 | 50 | $0.08 | 14k tokens |
| Functional tester | $10.99 | | | | | 28 | $0.39 | |
| Reviewer | $10.46 | | | | | 38 | $0.28 | |

Not priced: about 2.0M Haiku tokens.

**Local cost per day** (tester and reviewer not included).

```mermaid
xychart-beta
    x-axis ["11-23", "11-24", "11-25", "11-26", "11-27", "11-28", "11-29", "11-30", "12-01"]
    y-axis "USD"
    bar [6.81, 9.79, 32.71, 23.41, 30.94, 7.99, 6.41, 38.45, 13.65]
```

**What fills the context** (estimate from character counts, without system prompt, thinking and images).

| Agent | Command output | Tool calls | File reads | Prompts | Model replies | Other tools |
| --- | --- | --- | --- | --- | --- | --- |
| Chats and other sessions (incl. Lead chats) | 36% | 23% | 5% | 18% | 6% | 12% |
| Builder | 54% | 31% | 6% | 2% | 4% | 2% |
| Subagents | 60% | 24% | 1% | 3% | 0% | 11% |
| Lead (scheduled) | 76% | 11% | 5% | 1% | 6% | 0% |

**Repository at the end of phase 1** (305 files, 23125 lines; 7 files removed during the phase).

| Folder | Files | Lines | New | Changed |
| --- | --- | --- | --- | --- |
| tests/ | 88 | 11813 | 81 | 2 |
| infra/ | 91 | 3446 | 91 | 0 |
| scripts/ | 54 | 3229 | 52 | 2 |
| (root files) | 6 | 1454 | 1 | 5 |
| verify/ | 17 | 1091 | 17 | 0 |
| src/ | 15 | 783 | 8 | 2 |
| .claude/ | 20 | 606 | 1 | 10 |
| .github/ | 8 | 445 | 3 | 5 |
| docs/ | 4 | 148 | 1 | 3 |
| contract/ | 2 | 110 | 0 | 0 |

**Optimization strategy, biggest lever first.**
1. Chats are 65% of the cost: start a new session after each topic and compact earlier (threshold lowered to 150k on 2 Dec).
2. A chat starts with 80k tokens, a builder with 24k: switch off unused plugins, skills and connectors.
3. Command output is 54% of builder content: filter logs, print only needed fields.
4. Fewer fix rounds: smaller issues, concrete acceptance criteria, builder self-review before the PR.
5. Generate this report by script after every phase and record cost per agent run in `metrics.jsonl` (#114, #115).
6. Reviewer and tester stay: $21.45 over 66 runs catches defects before merge.
7. Opus only for `safety-critical`, Sonnet for the rest, effort medium at most.

**Caveats.**
- The 28-29 Nov peak is the agents fixing their own tooling, which is harder than ordinary code.
- The drop to about 2 rounds comes after rules and tests added from retrospectives, but 17 PRs is a trend, not proof.
- 24 Nov has 217 blocking findings from a few PRs, not an even spread. Fewer findings can also mean easier tasks.
- Phase 0 predates the metrics and has no numbers.

### Phase 2: Moonlight integration
Not started. It starts when the owner says so. Fill the same sections, then compare with phase 1: first-run green rate, fix rounds per PR, and cost per agent (builder, lead, reviewer, tester).
