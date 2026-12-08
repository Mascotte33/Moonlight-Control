# Moonlight Control

Monitors, controls and automates the [Moonlight](https://github.com/Mascotte33/Moonlight) bot on Linux workers
from a Windows PC, over Tailscale. It is also an experiment: can a team of AI agents build, test and ship it
while a human only decides?

```mermaid
flowchart LR
    D["Dashboard on the PC<br/>(phase 4, not built)"] -->|Tailscale| A["Agent on the worker"]
    A -->|command socket| B["Moonlight bot"]
    B -->|state| A
    B -->|serial| F["Arduino firmware"]
    A -->|alerts| T["Telegram"]
```

**Safety rules** (full list in [CLAUDE.md](CLAUDE.md)): the agent and dashboard never send game input; every stop,
pause and estop releases all inputs; `live_mode` is false in every automated run; services bind only to
127.0.0.1 or the Tailscale IP. [`contract/`](contract/) is the only coupling to the bot repo.

## Status

**Phases 0 to 3 are done. Phase 4 (dashboard) is not started.** Full plan: [docs/plan.md](docs/plan.md).

| # | Phase | Done when | State |
| --- | --- | --- | --- |
| 0 | Foundations | CI green, simulators cover all scenarios | Done |
| 1 | Machine hardening | Fresh machine ready with one command, nightly hardware test green | Done. Nightly test is green on one worker; a fresh install from zero was not re-checked |
| 2 | Moonlight integration | Bot passes the contract tests | Done, with `live_mode` false and a fake game loop |
| 3 | Agent MVP | Works end to end against the fake bot | Done |
| 4 | Dashboard MVP with E-STOP and staleness | Playwright suite green | Next |
| 5 | Releases, rollback, firmware flash, remote power | One-command deploy and rollback | |
| 6 | Observability in Docker on the PC | Alerts fire on simulated faults | |
| 7 | Config, profiles, sessions | Hot reload works | |
| 8 | k3s | Stack runs on k3s via Helm | |
| 9 | Extras: map, perception debug, Tauri | | |

**Not proven yet**
- The bot and agent have not run together on a real worker: `bot_service_exec_start` is unset ([#148](https://github.com/Mascotte33/Moonlight-Control/issues/148)).
- No Telegram alert has reached a real chat (no bot token yet).
- A remote pause during a GUI resume can be overwritten ([Moonlight#224](https://github.com/Mascotte33/Moonlight/issues/224)).

## Quick start (no game, no hardware)

Linux or WSL, with [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest -q
uv run mlc-fake-bot --scenario hunt &
export MLC_TOKEN=$(openssl rand -hex 32)    # the agent refuses to start without it
uv run mlc-agent &
curl -s localhost:8787/health
curl -s -H "Authorization: Bearer $MLC_TOKEN" localhost:8787/state
```

Scenarios: `hunt`, `low_hp`, `stuck`, `black_frame`, `arduino_lost`.

| Agent route | What |
| --- | --- |
| `GET /health` | Agent and bot health (the only route without a token) |
| `GET /state`, `WS /ws/state` | Latest bot state |
| `POST /command` | `pause`, `resume`, `stop`, `estop`, `reload_config`, `get_snapshot`, passed to the bot's command socket |
| `GET /logs`, `GET /screenshot` | Bot log tail and last frame |

| Setting | Default | What |
| --- | --- | --- |
| `MLC_TOKEN` | required | Bearer token |
| `MLC_BIND`, `MLC_PORT` | `127.0.0.1`, `8787` | Loopback or Tailscale address only |
| `MLC_TELEGRAM_TOKEN`, `MLC_TELEGRAM_CHAT_ID` | unset | Turn on Telegram alerts |
| `MLC_STATE_FILE`, `MLC_COMMAND_ENDPOINT`, `MLC_LOG_FILE` | see `src/mlc/agent/` | Where the bot publishes and listens |

## Repository map

| Path | What |
| --- | --- |
| `contract/` | Versioned JSON Schemas shared with the bot |
| `src/mlc/agent/` | Agent that runs on each worker |
| `src/mlc/sim/` | Fake bot and Arduino firmware emulator (`mlc-fake-bot`, `mlc-fake-arduino`) |
| `src/mlc/conformance/` | `mlc-contract-check`: contract test that runs against any bot |
| `src/mlc/hil/` | `mlc-hil-smoke`: nightly test against a real Arduino |
| `infra/ansible/` | Worker and CI machine setup |
| `scripts/agents/`, `scripts/ci/` | Agent team plumbing, PR gates, metrics and reports |
| `verify/features/` | What each user-facing feature does and how it is proven |
| `.github/workflows/` | CI, functional tester, independent review, nightly hardware test |

| Read | For |
| --- | --- |
| [docs/plan.md](docs/plan.md) | Phases, top risks, process change log |
| [docs/workflow.md](docs/workflow.md) | How an issue becomes a merged PR |
| [docs/agent-metrics.md](docs/agent-metrics.md) | What is measured and the targets |
| [docs/lessons.md](docs/lessons.md) | Mistakes not to repeat |

The tester and reviewer workflows need the repository secret `CLAUDE_CODE_OAUTH_TOKEN`
(from `claude setup-token`, uses a Claude subscription, no API key).

## Phase reports

### Phases side by side

| | Phase 1: hardening | Phase 2: integration | Phase 3: agent | Target |
| --- | --- | --- | --- | --- |
| When (2026) | 23 Nov to 7 Dec | 7 Dec | 7 to 8 Dec | |
| Merged PRs | 84 | 8 | 37 | |
| Green CI on the first run | 86% | 88% | 92% | 80% or more |
| Fix rounds per PR | 2.8 | 1.2 | 0.2 (about 1.0 counted the old way) | 1 or less |
| Blocking findings per PR | 3.3 | 0.25 | 0.14 | 0.5 or less |
| Functional FAIL per PR | 0.43 | 0.13 | 0.11 | 0.3 or less |
| Cost, USD | about 192 (to 1 Dec) | about 63 | about 81 | |

How to read it:
- Phase 3 fix rounds and FAILs are counted more strictly since #195, so they are **not comparable** with phases 1 and 2.
- Cost is the API list-price equivalent, not a subscription bill. Each phase was measured with a slightly different
  method, so compare the order of magnitude only.
- Metrics cover PRs in this repo, not in the Moonlight repo. Phases 2 and 3 are short, so they are samples, not trends.

### Phase 3: Agent MVP (7-8 Dec 2026)
**Delivered.** Control endpoints, WebSocket state, screenshot, logs, token auth, safe bind and Telegram alerts
(#151-#157, 7 of 7 closed). The end-to-end test against the fake bot passes (#186).

**Cost, about $81** (counted from the first phase 3 issue until 8 Dec, including follow-up work after the phase).

| Agent | USD | Share |
| --- | --- | --- |
| Builders | 40.84 | 51% |
| Functional tester (41 runs) | 13.13 | 16% |
| Reviewer (46 runs) | 12.72 | 16% |
| Lead chats | 10.28 | 13% |
| Lead subagents (plus 1.4M tokens with no price) | 3.86 | 5% |

**What we learned** (phase review #200) and what was done about it:

| Finding | Fix |
| --- | --- |
| Most FAILs came from the pipeline, not the code | A reviewer run without a verdict is INFRA with one rerun (#193); the tester's own commit no longer causes a FAIL (#194) |
| A hanging route could block estop | Fixed in #180, standing test added (#197) |
| Long resumed builder sessions burned the most tokens | Each fix round starts a fresh short session (#198) |
| Fix rounds read too high | Only real fix work is counted (#195) |

The effect of these fixes on cost is not measured yet; phase 4 will show it.
Also after the review: builders run the exact CI test command before stopping (#190), PR branches update only when
about to merge (#196), the agent alerts when the state file is unreadable (#216).

### Phase 2: Moonlight integration (7 Dec 2026, about 4 hours)
**Delivered.** Contract check for any bot (#136), systemd watchdog with release-all on every stop (#137), command socket,
safety rules and dead-man switch in the bot ([Moonlight#222](https://github.com/Mascotte33/Moonlight/pull/222)), and
`hp_critical` keeps healing while attacking and moving stop ([Moonlight#223](https://github.com/Mascotte33/Moonlight/pull/223)).
`mlc-contract-check` passes 12 of 12 against the real bot code.

**Cost, about $63:** subagents 35.56, chats 11.79, builder 9.16, tester 3.55, reviewer 2.74.

**What we learned**
1. Small, concrete issues halve the fix rounds.
2. Fresh Lead sessions work: chats fell from 65% to 19% of the cost.
3. Work in a repo without a builder pipeline lands on expensive subagents (57% of cost); fixed by #184.
4. Review pays off where tests do not reach: 7 blocking defects found on Moonlight#223.
5. Untested stop paths are the repeating defect (#141, guard test in #145).

### Phase 1: machine hardening (23 Nov to 1 Dec 2026)
The table above counts every PR merged until phase 2 started on 7 Dec (84), including follow-up work.
**Delivered.** Ansible base role (X11, autologin, no blanking), udev and ModemManager, Tailscale, self-hosted runner,
nightly hardware test, and the agent team itself (inbox, postman, PR gates, metrics). 11 of 11 issues closed.

**What we learned**
1. Long chats were 65% of the cost: one session per topic.
2. Command output was 54% of builder context: print only what is needed.
3. Fix rounds peaked (6 to 9 per PR) while agents fixed their own tooling, and fell to about 2 after retro rules and tests.
4. Tester and reviewer cost $21 over 66 runs and catch defects before merge.

<details>
<summary>Phase 1 full data (snapshot of 1 Dec, 65 PRs)</summary>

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

</details>

<details>
<summary>Generated numbers, charts and process change log</summary>

Written by `python scripts/ci/report-generate.py metrics.jsonl` from branch `agent-data`. The cost columns show 0
because per-run cost is not recorded there yet; use the cost tables above.

<!-- phase-report:start -->

### Generated phase report

|  | PRs | First-run green | Fix rounds | Per PR | Blocking | FAIL | Cost $ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Phase 1 | 84 | 72 of 84 | 234 | 2.8 | 278 | 36 | 0 |
| Phase 2 | 8 | 7 of 8 | 10 | 1.2 | 2 | 1 | 0 |
| Phase 3 | 37 | 34 of 37 | 7 | 0.2 | 5 | 4 | 0 |
| Since 2026-11-30 | 81 | 76 of 81 | 70 | 0.9 | 22 | 9 | 0 |

**Phase 2 vs phase 3**

| Metric | Phase 2 | Phase 3 | Difference |
| --- | --- | --- | --- |
| PRs | 8 | 37 | +29 |
| First-run green % | 88 | 92 | +4 |
| Fix rounds per PR | 1.2 | 0.2 | -1 |
| Blocking findings | 2 | 5 | +3 |
| Functional FAIL | 1 | 4 | +3 |
| builder $ | 0 | 0 | +0 |
| lead $ | 0 | 0 | +0 |
| reviewer $ | 0 | 0 | +0 |
| tester $ | 0 | 0 | +0 |

![Quality per day](docs/report/quality.svg)

![Cost per agent per phase](docs/report/cost.svg)

**Process changes**

| Date | Phase | Change | Metric it should move |
| --- | --- | --- | --- |
| 2026-12-08 | 3 | #198 each fix round starts a fresh short session | cost per agent run |
| 2026-12-08 | 3 | #196 PR branch updates only when about to merge | CI runner minutes |
| 2026-12-08 | 3 | #195 metrics count only real fix rounds and non-carried FAILs | fix rounds per PR |
| 2026-12-08 | 3 | #193 a reviewer run without a verdict is INFRA with one rerun | functional FAIL per PR |
| 2026-12-08 | 3 | #190 builder stop hook runs the exact CI test command | first-run green rate |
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

</details>
