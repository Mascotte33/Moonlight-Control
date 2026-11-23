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
