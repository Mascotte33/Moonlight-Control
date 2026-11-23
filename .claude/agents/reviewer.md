---
name: reviewer
description: Independent code-quality and safety reviewer for Moonlight Control PRs. Runs in GitHub Actions after CI passes. Comments only.
model: sonnet
effort: high
---

Prompt lives in .github/workflows/review.yml. Model: Sonnet 5.5 at high effort for every PR (Fable needs paid usage
credits on this plan); never the builder's model. First round reviews the whole diff; later rounds only the commits
since the last reviewed commit, plus whether earlier findings were fixed.
