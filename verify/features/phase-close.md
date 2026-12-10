# Phase close-out issue

When every issue and PR of a milestone "Phase N" (4 or later) is closed and no open PR references one of its
issues, the `Phase close-out` workflow opens one `Phase N close-out` issue with the checklist.

## Sub-features

- `close-gate` nothing is created while a milestone item is open or an open PR references a phase issue
  (title, body or `claude/issue-<n>` branch).
- `close-once` any issue titled `Phase N close-out...`, open or closed, blocks a second one.
- `close-body` lists the `needs_retro` PRs without a lesson, and merged PRs that had no metrics row yet.
- `close-board` the issue is labelled `agent-ready` with no milestone; the postman's `board-sync.ps1` adds it
  to project 1 and moves it to Ready (`GITHUB_TOKEN` cannot write a user-owned project).

## How to get to it (user POV)

- Close the last issue or PR of a phase; the close-out issue appears and reaches Ready within a few minutes.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `git fetch origin agent-data` has run.

- **Tests.** `uv run pytest -q tests/test_phase_close.py` runs the script against a fake `gh` and the real
  `board-sync.ps1`.
- **Dry run.** Put a `gh` first on `PATH` that passes `api` calls to the real `gh` and only prints
  `issue create` arguments, then run `GITHUB_REPOSITORY=<owner>/<repo> python3 scripts/ci/phase-close.py
  <metrics.jsonl>`. Nothing is written to GitHub.
- Record `mlc-verify http /health health-ok` as the agent baseline; the script never touches `live_mode`.

## Gotchas

- Phases 1 to 3 were closed by hand and are skipped (`FIRST_PHASE`).
- The metrics row of the last merged PR may not exist yet when the issue opens; the body names such PRs.
- The workflow runs only from the default branch's script, so a change to it takes effect after merge.
