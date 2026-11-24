---
name: self-audit
description: Weekly self-audit. Reviews the whole codebase against the risk register, checks agent metrics, and improves the agents' own instructions and skills.
---
1. Read docs/plan.md (risks), docs/lessons.md and docs/agent-metrics.md.
2. Codebase audit: for each risk in the register that applies to existing code, confirm a test
   covers it. Missing coverage -> an `agent-ready` issue each.
3. Metrics: find the metric furthest from its target over the last 2 weeks. Find its most common
   cause in the log and lessons. Open one `self-improvement` issue with a concrete change to a
   skill, CLAUDE.md, a hook or CI that targets it.
3b. Tokens: read `tokens.jsonl` on branch `agent-data` (last 2 weeks, per role and per run). Name the
   biggest consumer and its cause (re-reads, long logs, too many turns, wrong model or effort, runs that
   changed nothing) and open one `self-improvement` issue that cuts it without weakening any check.
4. Instructions health: CLAUDE.md under ~80 lines; no contradictory or stale rules; lessons whose
   prevention is now a test can be archived to the bottom.
5. Skills: update functional-test with any new failure scenario that escaped before.
6. Dependencies: list outdated packages; open an issue for any with security fixes.
7. Report the outcome in the weekly session; the Lead shows it on the status panel.
Never weaken tests, hard rules or safety checks.
