# Moonlight Control

Monitor, control and fully automate the [Moonlight](https://github.com/Mascotte33/Moonlight) bot
running on a Linux machine, from a Windows PC, over Tailscale.

Status: **phase 1 (machine hardening), phase 2 (Moonlight integration) and phase 3 (agent MVP) complete, phase 4 not started**. See [docs/plan.md](docs/plan.md) and the [phase reports](#phase-reports).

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
| `src/mlc/agent/` | Machine agent: control, WS state, screenshot, logs, token auth, Telegram alerts |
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

![Cost per agent split by token type](docs/phase-1/cost.svg)

![Context before the first word per agent](docs/phase-1/start.svg)

**What fills the context** (estimate from character counts, without system prompt, thinking and images).

![What fills the context per agent](docs/phase-1/context.svg)

**10 most expensive sessions.**

| Session | Cost | Requests | Peak context |
| --- | --- | --- | --- |
| Chats and other sessions (77ddd4b1) | $63.26 | 1242 | 169k |
| Chats and other sessions (80ee8edd) | $30.80 | 525 | 169k |
| Chats and other sessions (47868956) | $10.96 | 442 | 167k |
| Builder #103 (c0e9758e) | $8.39 | 161 | 218k |
| Builder #79 (2ce89adb) | $5.42 | 118 | 176k |
| Chats and other sessions (2b4e7ad0) | $5.28 | 123 | 166k |
| Chats and other sessions (3e2ea09d) | $4.70 | 182 | 167k |
| Builder #98 (b791bbee) | $3.97 | 87 | 143k |
| Chats and other sessions (faae9b03) | $3.63 | 193 | 166k |
| Builder #60 (7714a8af) | $3.42 | 67 | 104k |

**Repository map at the end of phase 1** (305 files, 23125 lines; 7 files removed during the phase). Dot colour: green new in phase 1, orange changed, grey unchanged. Changes are commits in the phase; reads count only the Read tool, so they are low.

**[Open the interactive review](https://mascotte33.github.io/Moonlight-Control/phase-1/)**: zoom the map, collapse folders, click a file to read it.

[![Repository map, top level](docs/phase-1/repo-map.svg)](https://mascotte33.github.io/Moonlight-Control/phase-1/)

**Hot files** (lines times changes plus reads).

| File | Lines | Changes | Reads |
| --- | --- | --- | --- |
| tests/test_functional_postman.py | 1960 | 17 | 25 |
| scripts/agents/panel.html | 565 | 9 | 3 |
| scripts/agents/postman.ps1 | 194 | 17 | 10 |
| infra/ansible/tests/test_tailscale_role.py | 390 | 6 | 2 |
| tests/test_pr_gate_functional.py | 383 | 6 | 2 |
| scripts/agents/write-panel.ps1 | 285 | 7 | 0 |
| tests/test_ai_job_triggers.py | 241 | 6 | 2 |
| .claude/agents/lead.md | 84 | 6 | 15 |
| .github/workflows/functional-test.yml | 102 | 14 | 3 |
| verify/features/lead-inbox.md | 103 | 12 | 3 |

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

### Phase 2: Moonlight integration (7 Dec 2026, about 4 hours)
**Scope.** Contract conformance check that runs against any bot (#136), systemd watchdog unit with release-all on every stop (#137),
control socket, safety rules and dead-man switch in the bot ([Moonlight#222](https://github.com/Mascotte33/Moonlight/pull/222), #138),
and `hp_critical` keeps healing, only attacking and moving stop ([Moonlight#223](https://github.com/Mascotte33/Moonlight/pull/223), #146).
4 of 4 issues closed. Done condition met: `mlc-contract-check` passes 12 of 12 against the real bot code with `live_mode` false.

**Process changes.** Moonlight PRs are gated by Moonlight CI, the contract check and a review by the other model.
The postman tells the Lead when the owner answers a `needs-human` item (#147).

**Results (7 merged PRs in this repo).**
| Metric | Phase 1 | Phase 2 |
| --- | --- | --- |
| PRs with green CI on the first run | 86% | 86% (6 of 7) |
| Fix rounds per PR | 2.8 | 1.3 |
| Blocking findings per PR | 3.3 | 0.3 |
| Functional FAIL per PR | 0.4 | 0.1 |

**Cost per agent**, as API list-price equivalent, counted from the first phase 2 issue on. Total about $62.80.

| Agent | Total | Output | Cache write | Cache read | Runs | Per run |
| --- | --- | --- | --- | --- | --- | --- |
| Subagents | $35.56 | $6.09 | $12.66 | $16.81 | 6 | $5.93 |
| Chats (incl. Lead chats) | $11.79 | $1.41 | $4.38 | $6.00 | 3 | $3.93 |
| Builder | $9.16 | $2.60 | $1.65 | $4.91 | 3 | $3.05 |
| Functional tester | $3.55 | | | | 10 | $0.36 |
| Reviewer | $2.74 | | | | 10 | $0.27 |

Not priced: about 1.6M Haiku tokens.

**Conclusions.**
1. Fix rounds halved, but phase 2 had small, concrete issues. Keep issues that size.
2. Chats fell from 65% to 19% of the cost: fresh Lead sessions work.
3. Subagents are now 57% of the cost; the three biggest cost $30. Work in the other repo has no builder pipeline, so give it one before phase 3 if it needs more such work.
4. Review pays off where tests do not reach: round 0 on Moonlight#223 found 7 blocking defects.
5. Untested stop paths are the repeating defect: #141 took 4 fix rounds over SIGTERM; a guard test was added (#145).

**Caveats.**
- 7 PRs in 4 hours is a sample, not a trend. Moonlight repo PRs are not in the metrics.
- Nothing ran on a real worker: `bot_service_exec_start` is still unset (#148). The GUI contract check used a fake game loop.
- A remote pause during a GUI resume can be overwritten ([Moonlight#224](https://github.com/Mascotte33/Moonlight/issues/224)).
- Cost is read from transcripts by hand, so the generated table below still shows $0.

### Phase 3: Agent MVP (7-8 Dec 2026)
**Scope.** The machine agent: control endpoints, WebSocket state, screenshot, logs, token auth, bind to 127.0.0.1 or the
Tailscale IP only, and Telegram alerts (#151-#157). 7 of 7 issues closed. Done condition met: the agent end-to-end test
against the fake bot passes (#186).

**Process changes.** The tester cites green CI instead of re-running the suite (#182). Moonlight repo issues go to builders (#184).

**Results (21 merged PRs).**
| Metric | Phase 2 | Phase 3 |
| --- | --- | --- |
| PRs with green CI on the first run | 7 of 8 | 20 of 21 (95%) |
| Fix rounds per PR | 1.2 | 1.2 |
| Blocking findings per PR | 0.25 | 0.19 |
| Functional FAIL per PR | 0.13 | 0.29 |

**Cost.** Builders used 37.1M tokens on 16 issues, 94% of them cache reads; #151 alone used 9.36M, the median is about 1.6M.
Reviewer $6.49 over 25 runs and tester $7.48 over 21 runs (both cumulative, not phase 3 only). Lead cost was not measured (#199).

**Conclusions** (from the phase review, #200).
1. Most FAILs came from the pipeline, not the code: tester timeouts, a fallback that posts a finding when an agent dies, and a race with the tester's own commit (#193, #194).
2. A hanging route could block estop; it was fixed in #180 and gets a standing test (#197).
3. Long builder sessions resumed for each fix round are the main token cost; fix rounds should start fresh (#198).
4. The fix round count includes the tester's test commits, so it reads too high (#195).

**Caveats.**
- The agent was tested only against the fake bot. Nothing ran on a real worker (#148).
- Telegram alerts were not sent to a real chat: no bot token yet.

<!-- phase-report:start -->

### Generated phase report

|  | PRs | First-run green | Fix rounds | Per PR | Blocking | FAIL | Cost $ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Phase 1 | 84 | 72 of 84 | 234 | 2.8 | 278 | 36 | 0 |
| Phase 2 | 8 | 7 of 8 | 10 | 1.2 | 2 | 1 | 0 |
| Phase 3 | 21 | 20 of 21 | 25 | 1.2 | 4 | 6 | 0 |
| Since 2026-11-30 | 65 | 62 of 65 | 88 | 1.4 | 21 | 11 | 0 |

**Phase 2 vs phase 3**

| Metric | Phase 2 | Phase 3 | Difference |
| --- | --- | --- | --- |
| PRs | 8 | 21 | +13 |
| First-run green % | 88 | 95 | +7 |
| Fix rounds per PR | 1.2 | 1.2 | +0 |
| Blocking findings | 2 | 4 | +2 |
| Functional FAIL | 1 | 6 | +5 |
| builder $ | 0 | 0 | +0 |
| lead $ | 0 | 0 | +0 |
| reviewer $ | 0 | 0 | +0 |
| tester $ | 0 | 0 | +0 |

![Quality per day](docs/report/quality.svg)

![Cost per agent per phase](docs/report/cost.svg)

**Process changes**

| Date | Phase | Change | Metric it should move |
| --- | --- | --- | --- |
| 2026-12-08 | 3 | #184 Moonlight repo issues are dispatched to builders | cost per agent run |
| 2026-12-08 | 3 | #182 tester cites green CI instead of re-running the suite | functional FAIL per PR |
| 2026-12-07 | 2 | #147 postman tells the Lead when the owner answers a needs-human item | issue to merge time |
| 2026-12-07 | 2 | #141 contract conformance check that runs against any bot | contract defects found before merge |
| 2026-12-07 | 1 | #132 postman pauses builders at the usage limit | infra failures |
| 2026-12-07 | 1 | #131 CI reruns on an INFRA tester verdict | fix rounds per PR |
| 2026-12-07 | 1 | #129 shorter command output for agents | cost per agent run |
| 2026-12-06 | 1 | #127 record human interventions, finding types, infra failures | human interventions per PR |
| 2026-12-06 | 1 | #115 phase report generated from metrics | time to compare phases |
| 2026-12-01 | 1 | #106 pr-metrics ignores skipped draft CI runs | first-run green rate |
| 2026-12-01 | 1 | #103 CI runs once per PR when it turns ready | CI runner minutes |
| 2026-12-01 | 1 | #98 escalation policy split from postman I/O | fix rounds per PR |
| 2026-12-01 | 1 | #96 gate decides which AI step runs; `if:` predicates removed from YAML | fix rounds per PR |
| 2026-12-01 | 1 | #99 agent scripts use REST (`gh api`) and pin `wsl -d Ubuntu-24.04` | fix rounds per PR |
| 2026-12-01 | 1 | #97 pr-gate is the sole judge of verdict freshness | fix rounds per PR |
| 2026-12-01 | 1 | #77 CI VM as code | fix rounds per PR |

<!-- phase-report:end -->
