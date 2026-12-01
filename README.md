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
- Watchdog for a dead postman (#110, in progress).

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

**Cost per agent (1 Dec 2026).** Dollars where CI logs report them (tester, reviewer); tokens where only transcripts exist (lead, builder).
| Agent | Cost | Runs | Per run |
| --- | --- | --- | --- |
| Builder | 80.7M tokens (92% of all tokens) | 18 | 4.5M tokens |
| Lead | 7.1M tokens | 50 | 0.14M tokens |
| Reviewer | $10.46 | 38 | $0.28 |
| Functional tester | $10.99 | 28 | $0.39 |

Token counts include cache reads, so they overstate spend compared with a bill. Lead and builder have no dollar figure yet:
the counter does not split input, output and cache tokens, so a price per model cannot be applied. Phase 2 should record that split per agent.

**Optimization strategy, biggest lever first.**
1. Fewer fix rounds: smaller issues (about 60 turns), concrete acceptance criteria, builder self-review before the PR. Target under 3M tokens at 2 rounds.
2. Record input, output, cache and dollar cost per agent run (lead, builder, tester, reviewer) in `metrics.jsonl`. The `agent_runs` field is always 0 today.
3. A script instead of an agent for work without judgment (watchdog, generating this report). A task repeated 3 times becomes an `automate` issue.
4. The Lead is cheap (heartbeat is 24 h); nothing more to gain there.
5. Reviewer and tester stay. $21.45 over 66 runs catches defects before merge.
6. Opus only for `safety-critical`, Sonnet for the rest, effort medium at most. Phase 2 touches the input path, so cost will rise on purpose.

**Caveats.**
- The 28-29 Nov peak is the agents fixing their own tooling, which is harder than ordinary code.
- The drop to about 2 rounds comes after rules and tests added from retrospectives, but 17 PRs is a trend, not proof.
- 24 Nov has 217 blocking findings from a few PRs, not an even spread. Fewer findings can also mean easier tasks.
- Phase 0 predates the metrics and has no numbers.

### Phase 2: Moonlight integration
Not started. It starts when the owner says so. Fill the same sections, then compare with phase 1: first-run green rate, fix rounds per PR, and cost per agent (builder, lead, reviewer, tester).
