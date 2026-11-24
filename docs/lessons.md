# Lessons

Read this file at the start of every session, before planning. Newest first.
Each lesson comes from a retro and names the check that now prevents it.

Format:
```
## YYYY-MM-DD — <short title> (PR #n)
- What happened: <one line>
- Root cause: <one line>
- Prevention: <rule added to CLAUDE.md | check added to skill X | test added>
```

## 2026-11-24 — Effort cap changed in code but not in panel label text (PR #21)
- What happened: Functional test FAILED on PR #21 because scripts/agents/panel.html still advertised "Opus high" for the tester; CI went red and a fix round was needed.
- Root cause: The cap was checked only where effort is set (frontmatter, CLI flags), so a user-facing label that describes the same setting was never checked; the label test was added only in the fix round.
- Prevention: test added (tests/test_effort_cap.py: test_panel_labels_do_not_advertise_high_effort, plus --effort=VALUE form now matched by the CLI-flag test).

## 2026-11-24 — Condensing CLAUDE.md dropped the testing gates (PR #23)
- What happened: A "same rules, shorter" CLAUDE.md rewrite lost the gate ordering rule and most gate checks; CI also failed on reworded phrases the doc tests require.
- Root cause: No test pinned the gate checks, and the rewrite was judged by line count and hand review, not by a rule-by-rule diff.
- Prevention: test added (`test_claude_md_keeps_every_testing_gate` in tests/test_self_improvement_docs.py)
## 2026-11-24 — Self-hosted hardware workflow left mutable action tags and a failure-only log upload (PR #36)
- What happened: Review of the nightly HIL workflow on the Arduino runner flagged unpinned actions (`@v4`, `@v6`) and an evidence upload gated on `failure()` only, so a cancelled job (20-minute timeout) or a serial open error lost `hil-smoke.json` and the logs; PR merged after 2 fix rounds.
- Root cause: The workflow tests asserted the literal `if:` string `failure()` and never checked runner trust or the cancelled and early-exit paths; no check looked at `uses:` pins for workflows that run on a machine with hardware access.
- Prevention: check added to skill functional-test (step 5b: on a self-hosted runner every `uses:` must be a full commit SHA, every evidence upload must run on `failure() || cancelled()`, and a missing report is a FAIL). No test added here: `test_failure_uploads_logs_and_agent_is_always_stopped` pins the current `failure()` value, and a stricter test would turn main red before the workflow fix lands.
