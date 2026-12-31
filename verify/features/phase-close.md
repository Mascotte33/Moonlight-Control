# Phase close-out

When every issue and PR of a milestone "Phase N" (4 or later) is closed and no open PR references one of its
issues, and no open milestone-less issue was filed since the phase started, the `Phase close-out` workflow opens
one `Phase N close-out` issue and the report PR, with no builder.

## Sub-features

- `close-gate` nothing is created while a milestone item is open or an open PR references a phase issue
  (title, body or `claude/issue-<n>` branch). A milestone item without `state` or `number` counts as not done,
  and the run log names it by number and title; other phases still close out.
- `close-strays` an open issue with no milestone, created at or after the phase start (`PHASE_STARTS`, else the
  creation time of the phase's first issue), also holds the close-out; closing it or giving it a later milestone
  lets the next run proceed. The window has no end on purpose (holding more is the safe side), and the run log
  names the holding issues. An item without `state` or `created_at` is skipped.
- `close-once` any issue titled `Phase N close-out...`, open or closed, blocks a second one.
- `close-body` lists the `needs_retro` PRs without a lesson, and merged PRs that had no metrics row yet.
- `close-report` the generated report files and README block go to branch `claude/issue-<n>` in a draft PR
  labelled `phase-close`. A phase newer than `PHASE_STARTS` starts at the creation time of its first issue,
  applied to the rows' `merged_at` for the report and the retro list; a stored `phase` is ignored.
  The PR says `Closes #<n>` unless a retro, a metrics row or the phase's README section is outstanding, then
  `Refs #<n>`.
- `close-readme` both checklists ask for an up-to-date README before the next phase starts: a `### Phase N` section
  and the status table and line. Without that section the report PR does not close the issue, so the phase stays open.
- `close-ready` the postman's `ready-close-out.ps1` marks that draft ready under the owner's `gh` login, which
  starts CI, the tester and the reviewer (a `GITHUB_TOKEN` PR does not start them).
- `close-errors` a failed `gh` call prints `gh <command> failed:` and what `gh` wrote to stderr in the job log,
  with the value of `GH_TOKEN` or `GITHUB_TOKEN` replaced by `***`.
- `close-fallback` if the PR step fails, the issue gets `agent-ready` and the manual checklist, so a builder does it;
  the workflow run is red. When only `gh pr create` fails, the pushed branch stays and the issue gets a comment with
  the branch name and the `gh pr create` command to run by hand. The same note heads the fallback issue body, also
  when the comment fails, so the builder sees that the branch is kept. A later run sees the close-out issue and does
  nothing.

## How to get to it (user POV)

- Close the last issue or PR of a phase; the close-out issue and its report PR appear, and within a few minutes
  the PR is ready and CI runs.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `git fetch origin agent-data` has run.

- **Tests.** `uv run pytest -q tests/test_phase_close.py` runs the script against a fake `gh`, a temporary git
  repository with a bare origin, and the real `board-sync.ps1` and `ready-close-out.ps1`.
- **Dry run.** Put a `gh` first on `PATH` that passes `api` calls to the real `gh` and only prints
  other arguments, then run `GITHUB_REPOSITORY=<owner>/<repo> python3 scripts/ci/phase-close.py
  <metrics.jsonl>`. Nothing is written to GitHub. Add `--root <clone>` only with a clone whose `origin` is a
  local bare repository, because the script pushes.
- Record `mlc-verify http /health health-ok` as the agent baseline; the script never touches `live_mode`.

## Gotchas

- The repository setting "Allow GitHub Actions to create and approve pull requests" must be on, or every
  close-out takes the fallback.
- The script writes only the generated README block; the status table and the phase narrative stay hand-written and are
  checked by `close-readme`, which looks only for the section heading, not for its content.
- Phases 1 to 3 were closed by hand and are skipped (`FIRST_PHASE`).
- The metrics row of the last merged PR may not exist yet when the issue opens; the body names such PRs.
- The workflow runs only from the default branch's script, so a change to it takes effect after merge.
