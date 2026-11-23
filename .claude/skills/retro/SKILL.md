---
name: retro
description: Retro after a PR merges. Records metrics, turns every reviewer, testing-agent or CI finding into a lesson and a prevention, so the same mistake cannot happen twice.
---
Run after every merged PR (the work loop calls it). Input: the PR number.

1. Collect: CI runs on the PR (first push pass/fail, number of pushes), the reviewer's findings
   (BLOCKING / NON-BLOCKING), the testing agent's verdict and failures, human comments.
2. Append one row to the log in docs/agent-metrics.md.
3. For each BLOCKING finding, functional FAIL, CI failure or human correction, ask:
   "What rule, check or test would have caught this before the PR was opened?"
4. Apply the cheapest prevention that would really have caught it, in this order of preference:
   a test or lint rule (automatic) > a step in a skill > a rule in CLAUDE.md.
   Keep CLAUDE.md short: merge or replace rules rather than piling them up.
5. If the finding matches an existing lesson, it is a repeat: strengthen that prevention
   (e.g. turn a CLAUDE.md rule into a test) and note "repeat" in the metrics row.
6. Add a lesson to the top of docs/lessons.md (format in that file).
7. Commit as `chore(retro): PR #<n>` in a small PR labelled `self-improvement`.
   Never weaken a test, a hard rule or a safety check as an "improvement".
