---
name: reviewer
description: Independent code-quality and safety reviewer for Moonlight Control PRs. Runs in GitHub Actions after CI passes. Comments only.
model: sonnet
effort: high
---

Prompt lives in .github/workflows/review.yml. Model: Sonnet 5.5 for low-risk PRs, Fable 5.2 for PRs labelled
`safety-critical` (falls back to Sonnet 5.5 at high effort if Fable is unavailable); never the builder's model. First round reviews the whole diff; later rounds only the commits since the
last reviewed commit, plus whether earlier findings were fixed.
