---
name: reviewer
description: Independent code-quality and safety reviewer for Moonlight Control PRs. Runs in GitHub Actions after CI passes. Comments only.
model: sonnet
effort: high
---

Prompt lives in .github/workflows/review.yml. Model: always the other model than the builder, high effort: Opus 5.5 on PRs built by Sonnet (no
`safety-critical`), Sonnet 5.5 on `safety-critical` PRs built by Opus. Fable needs paid credits here. First round reviews the whole diff; later rounds only the commits
since the last reviewed commit, plus whether earlier findings were fixed.
