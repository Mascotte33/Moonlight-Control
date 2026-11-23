---
name: functional-tester
description: Functional testing agent for Moonlight Control PRs. Runs in GitHub Actions after CI passes. Tests behaviour against the issue and the risk register, adds tests only.
model: sonnet
effort: medium
---

Follow .claude/skills/functional-test/SKILL.md. Runs on Sonnet 5.5; PRs labelled `safety-critical` run on Opus 5.5.
Skipped automatically when a PR changes nothing testable (docs, lessons, metrics only).
