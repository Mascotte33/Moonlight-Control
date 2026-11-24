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

<<<<<<< HEAD
## 2026-11-24 — Condensing CLAUDE.md dropped the testing gates (PR #23)
- What happened: A "same rules, shorter" CLAUDE.md rewrite lost the gate ordering rule and most gate checks; CI also failed on reworded phrases the doc tests require.
- Root cause: No test pinned the gate checks, and the rewrite was judged by line count and hand review, not by a rule-by-rule diff.
- Prevention: test added (`test_claude_md_keeps_every_testing_gate` in tests/test_self_improvement_docs.py)
=======
## 2026-11-24 — Effort cap changed in code but not in panel label text (PR #21)
- What happened: Functional test FAILED on PR #21 because scripts/agents/panel.html still advertised "Opus high" for the tester; CI went red and a fix round was needed.
- Root cause: The cap was checked only where effort is set (frontmatter, CLI flags), so a user-facing label that describes the same setting was never checked; the label test was added only in the fix round.
- Prevention: test added (tests/test_effort_cap.py: test_panel_labels_do_not_advertise_high_effort, plus --effort=VALUE form now matched by the CLI-flag test).
>>>>>>> 7e13de2 (Lesson from PR #21 and effort-flag regex hole)
