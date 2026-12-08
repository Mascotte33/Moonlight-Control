# Agent metrics

Rows are written automatically to `metrics.jsonl` on branch `agent-data` for every merged PR. The weekly self-audit picks the worst metric
and writes one improvement issue for it, labelled `self-improvement`.

| Metric | How it is counted | Target |
| --- | --- | --- |
| First-pass CI | PRs whose first push passed CI | ≥ 80% |
| Review findings | BLOCKING findings from the reviewer per PR | ≤ 0.5 |
| Functional-test failures | FUNCTIONAL-TEST: FAIL verdicts per PR | ≤ 0.3 |
| Fix rounds | Pushes after the first, per PR | ≤ 1 |
| Escaped bugs | Bugs found after merge (nightly HIL, later PRs) | 0 |
| Repeat mistakes | Findings matching an existing lesson | 0 |
| Agent runs per PR | Reviewer and tester workflow runs per merged PR (usage proxy) | ≤ 3 |

## Token usage

`tokens.jsonl` on branch `agent-data` has one row per finished agent run, exported daily at 03:00 from the Windows PC
(`scripts/agents/export-tokens.py`, no agent involved). Rows are keyed by `run_id`, so re-running never duplicates.

Fields: `run_id`, `date`, `timestamp` (ISO UTC), `role` (lead, builder, tester, reviewer), `issue`, `pr`, `model`, `effort`, `turns`, `tokens`,
`cache_read_tokens`. Tester and reviewer rows come from CI logs, which report turns but not tokens, so their token
fields are `null`. The file holds no prompts or transcript text.
