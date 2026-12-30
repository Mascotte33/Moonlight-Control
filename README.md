# Moonlight Control

Monitors, controls and automates the [Moonlight](https://github.com/Mascotte33/Moonlight) bot on Linux workers
from a Windows PC, over Tailscale. It is also an experiment: can a team of AI agents build, test and ship it
while a human only decides?

```mermaid
flowchart LR
    D["Dashboard in a browser on the PC"] -->|Tailscale| A["Agent on the worker"]
    A -->|command socket| B["Moonlight bot"]
    B -->|state| A
    B -->|serial| F["Arduino firmware"]
    A -->|alerts| T["Phone push"]
```

**Safety rules** (full list in [CLAUDE.md](CLAUDE.md)): the agent and dashboard never send game input; every stop,
pause and estop releases all inputs; `live_mode` is false in every automated run; services bind only to
127.0.0.1 or the Tailscale IP. [`contract/`](contract/) is the only coupling to the bot repo.

## Conclusions so far

Can AI agents build, test and ship this while a human only decides? **For code, yes. For real hardware, not proven yet.**
- Phases 3 and 4 met all four quality targets (see the table below). 145 PRs merged across phases 1 to 4.
- The first phase was the worst: agents spent most effort fixing their own pipeline. Fix rounds fell from 2.8 to 0.2 per PR.
- What worked: small concrete issues, fresh short sessions, a test or rule after every mistake, an independent review.
- What is still open: the agent, dashboard and bot together on a real worker, a real phone alert, and cost per
  merged PR, which went up in phase 4.

## Status

**Phases 0 to 6 are done, except Wake-on-LAN (#300), which is left for the end of the project. Phase 7 is in progress.** Full plan: [docs/plan.md](docs/plan.md).

| # | Phase | Done when | State |
| --- | --- | --- | --- |
| 0 | Foundations | CI green, simulators cover all scenarios | Done |
| 1 | Machine hardening | Fresh machine ready with one command, nightly hardware test green | Done. Nightly test is green on one worker; a fresh install from zero was not re-checked |
| 2 | Moonlight integration | Bot passes the contract tests | Done, with `live_mode` false and a fake game loop |
| 3 | Agent MVP | Works end to end against the fake bot | Done |
| 4 | Dashboard MVP with E-STOP and staleness | Playwright suite green | Done. Not yet tried against a real worker |
| 5 | Releases, rollback, firmware flash, remote power | One-command deploy and rollback | Done, except Wake-on-LAN (#300), moved to the end of the project |
| 6 | Observability in Docker on the PC | Alerts fire on simulated faults | Done. Runs on the PC and survived a restart; a real alert fired and resolved on the canary |
| 7 | Phone app: status, controls, E-STOP and push alerts | Phone gets a push from the canary, phone E-STOP releases inputs | In progress |
| 8 | Config, profiles, sessions | Hot reload works | |
| 9 | k3s | Stack runs on k3s via Helm | |
| 10 | Extras: map, perception debug, Tauri | | |
| End | Wake-on-LAN on real hardware | Worker powers off and wakes on command | Left for last (#300) |

**Not proven yet**
- The bot service passed its canary on one worker ([#148](https://github.com/Mascotte33/Moonlight-Control/issues/148)),
  but the agent and dashboard have not run together with it there.
- With a config that fails to load, the bot unit never becomes ready and times out
  ([Moonlight#229](https://github.com/Mascotte33/Moonlight/issues/229)).
- No alert has reached a real phone yet (#361).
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

Scenarios: `hunt`, `low_hp`, `stuck`, `black_frame`, `arduino_lost`, `skills_closed`, `old_bot`.

| Agent route | What |
| --- | --- |
| `GET /health` | Agent and bot health (the only route without a token) |
| `GET /state`, `WS /ws/state` | Latest bot state |
| `POST /command` | `pause`, `resume`, `stop`, `estop`, `reload_config`, `get_snapshot`, passed to the bot's command socket |
| `GET /logs`, `GET /screenshot` | Bot log tail and last frame |
| `GET /dashboard` | Browser dashboard; the page is public, its API calls need the token |

| Setting | Default | What |
| --- | --- | --- |
| `MLC_TOKEN` | required | Bearer token |
| `MLC_BIND`, `MLC_PORT` | `127.0.0.1`, `8787` | Loopback or Tailscale address only |
| `MLC_STATE_FILE`, `MLC_COMMAND_ENDPOINT`, `MLC_LOG_FILE` | see `src/mlc/agent/` | Where the bot publishes and listens |

## Repository map

| Path | What |
| --- | --- |
| `contract/` | Versioned JSON Schemas shared with the bot |
| `src/mlc/agent/` | Agent that runs on each worker, including the dashboard page it serves |
| `src/mlc/sim/` | Fake bot and Arduino firmware emulator (`mlc-fake-bot`, `mlc-fake-arduino`) |
| `src/mlc/conformance/` | `mlc-contract-check`: contract test that runs against any bot |
| `src/mlc/hil/` | `mlc-hil-smoke`: nightly test against a real Arduino |
| `src/mlc/observability/` | `mlc-fault-sim`: proves alerts fire and resolve on simulated faults |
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
| `HANDOFF.md` (local, rewritten every minute) | Point a new AI session here to continue the work |

The tester and reviewer workflows need the repository secret `CLAUDE_CODE_OAUTH_TOKEN`
(from `claude setup-token`, uses a Claude subscription, no API key). When that account ends without a verdict,
for example at its usage limit, the second attempt uses `CLAUDE_CODE_OAUTH_TOKEN_FALLBACK`, a token of another
account; without that secret it uses the first one again. The second attempt starts only while that other account is below 80%
of its five-hour and weekly limits; at 80%, or when its use cannot be read, the job ends without a verdict (`INFRA`).
Renew an expired or revoked fallback token, or remove the secret: while it is set, no second attempt uses the first one.

## Phase reports

### Phases side by side

| | Phase 1: hardening | Phase 2: integration | Phase 3: agent | Phase 4: dashboard | Target |
| --- | --- | --- | --- | --- | --- |
| When (2026) | 23 Nov to 7 Dec | 7 Dec | 7 to 8 Dec | 10 Dec | |
| Merged PRs | 84 | 8 | 37 | 9 | |
| Green CI on the first run | 86% | 88% | 92% | 100% | 80% or more |
| Fix rounds per PR | 2.8 | 1.2 | 0.2 (about 1.0 counted the old way) | 0.2 | 1 or less |
| Blocking findings per PR | 3.3 | 0.25 | 0.14 | 0.11 | 0.5 or less |
| Functional FAIL per PR | 0.43 | 0.13 | 0.11 | 0.00 | 0.3 or less |
| Cost, USD | about 192 (to 1 Dec) | about 63 | about 81 | about 61 | |

How to read it:
- Phase 1 cost covers the 65 PRs merged until 1 Dec; the PR count covers all 84.
- Phase 3 fix rounds and FAILs are counted more strictly since #195, so they are **not comparable** with phases 1 and 2.
- Cost is the API list-price equivalent, not a subscription bill. Each phase was measured with a slightly different
  method, so compare the order of magnitude only.
- Metrics cover PRs in this repo, not in the Moonlight repo. Phases 2 to 4 are short, so they are samples, not trends.
- The phase 3 column is the snapshot of 8 Dec. The generated table below counts 44 PRs for phase 3, because work
  merged until milestone 4 was created (10 Dec 14:33 UTC) is labelled phase 3, including the first dashboard PR (#232).
- Phase 4 quality covers the 9 PRs merged after that time, until 10 Dec 21:07 UTC. Its cost covers all agent work from the first phase 4
  issue (9 Dec 12:54 UTC), so the two do not cover the same PRs.

### Phase 6: Observability in Docker on the PC (19-30 Dec 2026)
**Delivered.** The agent exposes `/metrics`; Prometheus, Alertmanager and Grafana run in Docker on the PC, bound to
127.0.0.1, with a fleet dashboard and alert rules tested by `promtool` and by simulated faults. On the canary
`MlcBotStale` fired and resolved, and the stack came back by itself after the PC restarted (#319). Alerts first went to
Telegram; phone pushes replaced it in phase 7. Open: a rollback of the bot release was not tried in that canary run,
and the canary alert check has an open bug (#442).

**Quality** (22 PRs, one more has no metrics row): 19 green on the first run (86%), 16 fix rounds, 10 blocking
findings, 9 functional FAILs. These numbers include #310 (the lesson for #308) and #311 (the Phase 5 close-out), both
merged just after Phase 6 started; #310 accounts for 1 of the fix rounds and 1 of the blocking findings.
**Cost, about $50**: builders 27.31, tester 13.24, reviewer 9.41. Lead cost was not recorded.

**What we learned**: lessons per PR are in [docs/lessons.md](docs/lessons.md). Fix rounds went up from 4 to 16. Two of
the three process targets set for this phase were missed: one tester run repeated after a rebase-only push (#325) and
two fix rounds for non-blocking findings, one of them after the rule against it merged (#326). No PR was dropped for being oversized (#327).

### Phase 5: Releases and rollback (11-19 Dec 2026)
**Delivered.** One-command bot deploy with rollback, a deploy check that passes when no bot runs, a firmware flash
that restarts the bot only if it was active, playbooks that pass `--check` on a fresh host, and a `bot_release` guard
that refuses a ref without `uv.lock` before any change. Open: #300, Wake-on-LAN power off and wake, parked because
the canary is Wi-Fi only.

**Quality** (19 PRs): 16 green on the first run (84%), 4 fix rounds, 2 blocking findings, 5 functional FAILs.
**Cost, about $58**: builders 40.77, tester 12.59, reviewer 4.2.

**What we learned**: the deploy feature map was not updated for the no-bot check (lesson #308); lessons for #262,
#284, #286 and #291 are in [docs/lessons.md](docs/lessons.md). Functional FAILs went up from 1 to 5, so the tester
caught more per PR than in phase 4.

### Phase 4: Dashboard MVP (9-10 Dec 2026)
**Delivered.** A dashboard served by the agent: token entry, live state with a staleness banner, an always-visible
E-STOP, pause, resume and stop controls, screenshot and log panels, with a Playwright suite in CI (#225-#229, 5 of 5
closed). The bot service canary on a real worker passed (#148): the unit reaches `active`, a stop releases all inputs,
`live_mode` stayed false and no game input was sent. The agent and dashboard were not part of that run.

**Cost, about $61** (from the first phase 4 issue until 10 Dec 21:00 UTC, including follow-up work from phase 3).

| Agent | USD | Share |
| --- | --- | --- |
| Builders | 24.92 | 41% |
| Lead and other chats | 24.81 | 40% |
| Functional tester (14 runs) | 8.22 | 13% |
| Reviewer (15 runs) | 2.91 | 5% |
| Lead subagents (plus 1.7M tokens with no price) | 0.43 | 1% |

The last Lead chat was still open when this was counted, and so was the session writing this report, which is not
included. The window holds 11 merged PRs in this repo, about $5.6 each against $2.2 in phase 3.

**What we learned**

| Finding | Fix |
| --- | --- |
| A rebase onto main broke the setup of two E-STOP tests after they were reviewed | Tester step 5n: tests assert their precondition and are re-run on the new head (#236) |
| The test tool built the respawned agent's environment separately from the launch one | Test that compares them (#236) |
| The canary found what the fake stack could not: no working directory, and ready only after calibration | #240 and [Moonlight#228](https://github.com/Mascotte33/Moonlight/pull/228) |
| All 3 PRs not green on the first run had their first CI run cancelled, not failed | Fixed in #249: a cancelled run no longer counts; rows for #233, #238 and #242 recomputed |

The phase 3 cost fixes did not show a lower cost per PR. Per CI run the reviewer got cheaper ($0.19 against $0.28)
and the tester dearer ($0.59 against $0.32).

### Phase 3: Agent MVP (7-8 Dec 2026)
**Delivered.** Control endpoints, WebSocket state, screenshot, logs, token auth, safe bind and alerts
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

**[Open the interactive review of phase 1](https://mascotte33.github.io/Moonlight-Control/phase-1/)**: repository map, hot files and the most expensive sessions.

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
<summary>Generated numbers and charts</summary>

Written by `python scripts/ci/report-generate.py metrics.jsonl` from branch `agent-data`. The cost columns show 0
because per-run cost is not recorded there yet; use the cost tables above.

<!-- phase-report:start -->

### Generated phase report

|  | PRs | First-run green | Fix rounds | Per PR | Blocking | FAIL | Cost $ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Phase 1 | 84 | 72 of 84 | 234 | 2.8 | 278 | 36 | 55.01 |
| Phase 2 | 8 | 7 of 8 | 10 | 1.2 | 2 | 1 | 9.16 |
| Phase 3 | 44 | 40 of 44 | 8 | 0.2 | 5 | 5 | 54.43 |
| Phase 4 | 23 | 22 of 23 | 3 | 0.1 | 1 | 1 | 36.74 |
| Phase 5 | 19 | 16 of 19 | 4 | 0.2 | 2 | 5 | 57.56 |
| Phase 6 | 22 | 19 of 22 | 16 | 0.7 | 10 | 9 | 49.96 |
| Phase 7 | 43 | 38 of 43 | 24 | 0.6 | 6 | 14 | 63.48 |
| Since 2026-11-30 | 195 | 177 of 195 | 118 | 0.6 | 41 | 39 | 322.74 |

**Phase 6 vs phase 7**

| Metric | Phase 6 | Phase 7 | Difference |
| --- | --- | --- | --- |
| PRs | 22 | 43 | +21 |
| First-run green % | 86 | 88 | +2 |
| Fix rounds per PR | 0.7 | 0.6 | -0.1 |
| Blocking findings | 10 | 6 | -4 |
| Functional FAIL | 9 | 14 | +5 |
| builder $ | 27.31 | 36.7 | +9.39 |
| lead $ | 0 | 0 | +0 |
| reviewer $ | 9.41 | 11.73 | +2.32 |
| tester $ | 13.24 | 15.05 | +1.81 |

![Quality per day](docs/report/quality.svg)

![Cost per agent per phase](docs/report/cost.svg)

<!-- phase-report:end -->

</details>
