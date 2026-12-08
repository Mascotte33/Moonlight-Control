---
name: retro
description: Retro after a PR merges. Records metrics, turns every reviewer, testing-agent or CI finding into a lesson and a prevention, so the same mistake cannot happen twice.
---

Called through the `retro-writer` subagent, only for merged PRs whose metrics row has `needs_retro: true`.
One call covers every such PR since the last retro; do steps 1-5 for each, then step 6 once.
A retro PR whose own findings are only wording is fixed in place and gets no retro of its own.
The numbers are already collected by the `Retro data` workflow into `metrics.jsonl` on branch `agent-data`;
do not recount them.

1. Read the PR's review and functional-test comments for the findings.
2. For each finding ask: what rule, check or test would have caught this before the PR was opened?
3. Apply the cheapest prevention that really would have caught it, in this order:
   a test or lint rule, then a step in a skill, then a rule in CLAUDE.md. A rule in CLAUDE.md is only proposed in the lesson; the weekly auditor
   applies it. Targets to beat are in docs/agent-metrics.md.
4. If the finding matches an existing lesson it is a repeat: strengthen that prevention and mark the lesson "repeat".
5. Add the lesson to the top of docs/lessons.md (format in that file).
6. Open one small PR for the whole batch, labelled `self-improvement`. Never weaken a test, a hard rule or a safety check.
