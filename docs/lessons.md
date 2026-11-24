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

## 2026-11-24 — Condensing CLAUDE.md dropped the testing gates (PR #23)
- What happened: A "same rules, shorter" CLAUDE.md rewrite lost the gate ordering rule and most gate checks; CI also failed on reworded phrases the doc tests require.
- Root cause: No test pinned the gate checks, and the rewrite was judged by line count and hand review, not by a rule-by-rule diff.
- Prevention: test added (`test_claude_md_keeps_every_testing_gate` in tests/test_self_improvement_docs.py)
