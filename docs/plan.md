# Plan (summary)

The full, living plan with the risk register is the shared doc "Moonlight Control — Project Plan".
This file is the copy agents read.

## Phases
| # | Phase | Done when |
| --- | --- | --- |
| 0 | Foundations: contract, fake bot, fake Arduino, CI, review agents | CI green; simulators cover all scenarios |
| 1 | Machine hardening (Ansible base role, Mint 22.3 Cinnamon, X11, LightDM autologin, no blanking/lid sleep, ModemManager off, udev, Tailscale, self-hosted runner, nightly HIL) | Fresh machine ready with one command; nightly HIL green |
| 2 | Moonlight integration PR: safety rules, systemd watchdog, release-all, telemetry snapshots, command socket, dead-man switch | Bot passes contract tests against this repo |
| 3 | Agent MVP: control, WS state, screenshot, logs, token auth, Tailscale bind, alerts (now phone push, #359/#360) | Works end to end against fake bot |
| 4 | Dashboard MVP with E-STOP and staleness | Playwright suite green |
| 5 | Full automation: releases, rollback, firmware flash | One-command deploy and rollback |
| 6 | Observability in Docker on the PC (WSL2) | Alerts fire on simulated faults |
| 7 | Phone app: fleet hub, installable PWA with E-STOP, Web Push as the only alert channel (#357–#361) | Canary alert arrives as a phone push; phone E-STOP releases inputs |
| 8 | Config, profiles, sessions | Hot reload works |
| 9 | k3s in WSL2 or a Hyper-V VM | Stack runs on k3s via Helm |
| 10 | Extras: map, perception debug, Tauri | — |
| End | Wake-on-LAN on real hardware (#300), last by the owner's decision | A worker powers off and wakes on command |

## Phase 4 release: canary and rollback
- Gate: `mlc-verify dashboard-all` passes on the fake stack and the nightly HIL run is green.
- Canary: update one machine first, run `uv run python -m mlc.hil.dashboard_check http://<agent ip>:8787`,
  open `/dashboard/`, and with `live_mode` false confirm one E-STOP before updating the next machine.
- Rollback: the dashboard ships inside the agent package, so check out the previous commit, `uv sync` and
  restart `mlc-agent`. No data or contract migration. The bot keeps running and stopping without it.

## Top risks (full register in the shared doc)
- X11 only: mss cannot capture Wayland. Pin the Cinnamon X11 session.
- Screen blanking/lock, lid sleep, no auto-login: bot goes blind. Phase 1 disables them.
- ModemManager grabs the Leonardo: udev ignore rule or remove it.
- Tailscale key expiry after ~180 days: disable for the machine.
- Network loss: the bot must stay safe on its own (local safety rules, dead-man switch).
- Phone app: the hub binds to 127.0.0.1 behind `tailscale serve`, control needs a token, push payloads and the repo
  carry no secrets (VAPID key stays outside it), and the phone has no `live_mode` switch.
- Local CI runner (billing fallback) runs PR code with secrets and passwordless sudo on a persistent WSL distro:
  same-repo PRs only (forks stay on GitHub-hosted), actions pinned to SHAs, distro isolated from the builders'.

## Environment
- Machine: Linux Mint 22.3 Cinnamon (Ubuntu 24.04 base), X11, LightDM.
- PC: Windows with WSL2 (Ansible, Docker, k3s run there).
- Alerts: Web Push to the phone app, the only channel.

## Review pipeline
Implementer (Claude) -> CI -> functional testing agent (Claude, tests only) -> independent reviewer
(Claude Sonnet 5.6 high, comments only) -> auto-merge for low-risk labels, human approval for `needs-human`.

## Process changes log
What changed in the agent process, newest first. Add a row when a PR changes how agents work; the Metric column names the metric it should move, and the charts mark the date.

| Date | Phase | Change | Why | Metric |
| --- | --- | --- | --- | --- |
| 2026-12-31 | 7 | #568 follow-up issues hold whole findings, a safety term on any line adds `safety-critical`, and "none" and pure fix reports are not filed (#530) | A safety term below the first line was missed, and closed findings came back as issues | PRs per phase in the report |
| 2026-12-30 | 7 | #493 builders test parsers with real samples, prove workflow changes on their real trigger, test bad outside input, and never push a bare rebase after a FAIL (#486) | The same kinds of finding kept coming back | functional FAILs |
| 2026-12-29 | 7 | #453 the second reviewer or tester attempt uses the token of another account; a tester that left no evidence gets a full second run (#452) | One account at its usage limit left PRs without a verdict | infra failures |
| 2026-12-29 | 7 | #451 the CI suite runs in two parallel jobs with work stealing behind the `python` gate; the builder stop hook and rebase prompt use the same test command (#444) | One job hit its 15 minute limit and cancelled green PRs | issue to merge time |
| 2026-12-29 | 7 | #422 an INFRA verdict status and a replaced cancelled run are not red CI, for fix rounds and the merge gate (#390) | They started fix rounds with nothing to fix and blocked merges | fix rounds per PR |
| 2026-12-22 | 6 | #351 the machine operator files code bugs as issues and never merges (#321) | In phase 5 it opened and merged code PRs itself (#301, #306, #307, #308) | human interventions per PR |
| 2026-12-22 | 6 | #349 a phase is not closed until README.md has its section; the converge check is its own CI job | README was out of date, and the ansible job was cancelled at its time limit three times | first-run green rate |
| 2026-12-22 | 6 | #340 verdicts carry over when a push is only a rebase (#325) | An unchanged patch was reviewed and tested again | cost per agent run |
| 2026-12-19 | 6 | #341 dispatcher refuses issues with too wide a scope (#327) | Oversized issues ended as dropped PRs | fix rounds per PR |
| 2026-12-19 | 6 | #339 non-blocking findings go to one follow-up issue, not a fix round (#326) | Passing PRs waited for optional fixes | fix rounds per PR |
| 2026-12-19 | 6 | #338 CI fails a user-facing change that leaves `verify/features/` alone (#323) | The feature map fell behind the product | functional FAILs |
| 2026-12-19 | 6 | #337 metrics record real builder effort, operator sessions and the right phase (#324) | These columns were wrong | cost per agent run |
| 2026-12-19 | 6 | #336 CI rehearses a fresh canary host in containers (#322) | Bugs #302 to #305 were found only on the canary | functional FAILs |
| 2026-12-19 | 6 | #335 test and review verdicts are commit statuses (#320) | They could not be required checks on main | issue to merge time |
| 2026-12-11 | 5 | #274 phase-close treats a milestone member without state as not done (#273) | One malformed item crashed the close-out check | human interventions per PR |
| 2026-12-11 | 5 | #266 a row's phase is derived from merged_at at read time (#252) | Stored phase went stale when a phase start was added | PRs per phase in the report |
| 2026-12-11 | 5 | #268 a cancelled CI run is not a failed first pass (#249) | Cancelled runs lowered first-run green | first-run green rate |
| 2026-12-11 | 5 | #265 dispatcher refuses agent-ready issues that list `.claude/` files (#253) | Builders cannot edit `.claude/`, so the issue stalled | STALLED events |
| 2026-12-11 | 5 | #262 close-out waits for milestone-less issues filed during the phase (#254) | One stray issue let a phase close early | human interventions per PR |
| 2026-12-11 | 5 | #267 token export installed and watched (#250) | Cost columns went stale without notice | cost per agent run |
| 2026-12-10 | 4 | #242 `[mlc:` status comments are not human comments (#241) | Agent comments posted from the owner's account counted as human | human interventions per PR |
| 2026-12-08 | 3 | #198 each fix round starts a fresh short session | Resumed builder sessions burned the most tokens | cost per agent run |
| 2026-12-08 | 3 | #196 PR branch updates only when about to merge | Every update restarted CI and the AI jobs | CI runner minutes |
| 2026-12-08 | 3 | #195 metrics count only real fix rounds and non-carried FAILs | Tester commits and copied verdicts inflated the numbers | fix rounds per PR |
| 2026-12-08 | 3 | #193 a reviewer run without a verdict is INFRA with one rerun | A dead agent looked like a finding | functional FAIL per PR |
| 2026-12-08 | 3 | #190 builder stop hook runs the exact CI test command | Local runs passed where CI failed | first-run green rate |
| 2026-12-08 | 3 | #184 Moonlight repo issues are dispatched to builders | Subagents were 57% of phase 2 cost | cost per agent run |
| 2026-12-08 | 3 | #182 tester cites green CI instead of re-running the suite | Suite timeouts became FAIL | functional FAIL per PR |
| 2026-12-07 | 2 | #147 postman tells the Lead when the owner answers a needs-human item | Owner answers sat unread | issue to merge time |
| 2026-12-07 | 2 | #141 contract conformance check that runs against any bot | Phase 2 gate for PRs in the Moonlight repo | contract defects found before merge |
| 2026-12-07 | 1 | #132 postman pauses builders at the usage limit | Builders died mid-task at the limit | infra failures |
| 2026-12-07 | 1 | #131 CI reruns on an INFRA tester verdict | A broken tool looked like a code failure | fix rounds per PR |
| 2026-12-07 | 1 | #129 shorter command output for agents | Command output filled the context | cost per agent run |
| 2026-12-06 | 1 | #127 record human interventions, finding types, infra failures | Metrics could not say why a PR was slow | human interventions per PR |
| 2026-12-06 | 1 | #115 phase report generated from metrics | Report was hand-written | time to compare phases |
| 2026-12-01 | 1 | #106 pr-metrics ignores skipped draft CI runs | Draft runs counted as fix rounds and triggered needless retros | first-run green rate |
| 2026-12-01 | 1 | #103 CI runs once per PR when it turns ready | CI on every draft push wasted runner time | CI runner minutes |
| 2026-12-01 | 1 | #98 escalation policy split from postman I/O | Policy was mixed with GitHub and process calls | fix rounds per PR |
| 2026-12-01 | 1 | #96 gate decides which AI step runs; `if:` predicates removed from YAML | One place decides, YAML only reads it | fix rounds per PR |
| 2026-12-01 | 1 | #99 agent scripts use REST (`gh api`) and pin `wsl -d Ubuntu-24.04` | GraphQL budget exhausted; builders must never start in the game distro | fix rounds per PR |
| 2026-12-01 | 1 | #97 pr-gate is the sole judge of verdict freshness | Several places judged freshness differently | fix rounds per PR |
| 2026-12-01 | 1 | #77 CI VM as code | Runner setup was manual | fix rounds per PR |
| earlier | 1 | Agents report to the Lead through an inbox; the postman (no model) runs fix rounds and merges | Lead no longer polls the board | fix rounds per PR |
