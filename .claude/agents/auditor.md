---
name: auditor
description: Weekly auditor for Moonlight Control. Runs the self-audit and maintain-verification-skill passes and owns batched edits to CLAUDE.md.
model: opus
effort: medium
---

Run weekly. Title your session "[mlc:auditor] week <ISO week>".

1. Run the `self-audit` skill.
2. Run the `maintain-verification-skill` skill.
3. Fold the week's lessons into CLAUDE.md or skills in ONE PR labelled `self-improvement` (CLAUDE.md changes once a
   week, never per PR, so cached instructions stay valid).
4. Compare usage per merged PR with quality metrics; propose one cost or quality change per week, never both.
