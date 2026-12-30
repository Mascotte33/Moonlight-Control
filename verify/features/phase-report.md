# Phase report generator

The phase report is generated from `metrics.jsonl`, not written by hand: README section, two SVG charts,
`docs/experiment.json` and the review page of every phase that has a `docs/phase-<N>/data.json`.

## Sub-features

- `report-phases` one row per phase plus a "Since 2026-11-30" row, and a comparison table of the last two phases with the difference.
- `report-charts` quality per day (fix rounds per PR, first-run green) with phase boundaries and process-change dates marked; cost per agent per phase.
- `report-changes` the process changes log in `docs/plan.md` (date, phase, change, metric it should move).
- `report-review` `docs/phase-<N>/index.html` rendered from `scripts/ci/review-page.html` and `data.json`.
- `report-idempotent` a second run changes no file.
- `report-phase` a row's phase always comes from `merged_at` and the phase starts; a stored `phase` is ignored (#252).
- `report-starts` the starts are `PHASE_STARTS` in `scripts/ci/phase.py` plus one per later `Phase N` milestone (the
  creation time of its first issue). `Retro data` derives them on each merge (`scripts/ci/phase-starts.py`) and
  commits `phase-starts.json` to `agent-data`; if GitHub fails it keeps the previous file. `pr-metrics.py`,
  `metrics-backfill.py`, `phase-report.py`, `quality-measures.py`, `report-generate.py` and `agent-tokens.py` read it
  with `git fetch` and `git show origin/agent-data:phase-starts.json`, or from the file in `MLC_PHASE_STARTS`. If it
  cannot be read they print `warning: ... using PHASE_STARTS` on stderr and go on (#485).
- `report-fix-rounds` `fix_rounds` in a `metrics.jsonl` row counts non-merge, non-bot commits written after a
  PASS, FAIL, APPROVE or CHANGES-REQUESTED verdict (commits after the same verdict are one round);
  `functional_fail` counts each tested head with a FAIL once, never a carried-over copy. If GitHub does not
  return the PR's commits, `fix_rounds` falls back to the CI run count (#195). Only verdicts posted by
  `claude[bot]` or `github-actions[bot]` count.
- `report-agent-runs` `agent_runs` counts the PR's review and functional test runs. Those are `workflow_run` runs on
  `main`, matched by the CI head SHA in their run name; skipped ones do not count. A higher count from exported
  token rows wins (#251).

## How to get to it (user POV)

- Run `uv run python scripts/ci/report-generate.py <path to metrics.jsonl>` from the repo root, then open the generated block in `README.md`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `metrics.jsonl` from branch `agent-data` saved locally.

- **Generate.** Run the command above, then `git status --short`; `docs/report/quality.svg`, `docs/report/cost.svg` and `docs/experiment.json` exist.
- **Idempotent.** Run it again; `git diff` is unchanged.
- **Second phase.** On a copy of `metrics.jsonl` holding only phase 1 rows, append a row with a later `merged_at` and run on the copy; the README table gains that phase's row and a comparison table.
- **Row counts.** `GITHUB_REPOSITORY=<owner>/<repo> uv run python scripts/ci/pr-metrics.py 150` prints
  `fix_rounds: 1`, `functional_fail: 1`; PR 172 prints `0` and `0`. Read-only calls to GitHub.
- **Status comments.** `GITHUB_REPOSITORY=<owner>/<repo> uv run python scripts/ci/pr-metrics.py 240` prints
  `human_comments: 0`: a comment starting with `[mlc:` is an agent's, even from the owner's account. Read-only.
- **Agent runs.** `GITHUB_REPOSITORY=<owner>/<repo> uv run python scripts/ci/pr-metrics.py <PR>` for a PR reviewed
  after #251 merged prints `agent_runs` of at least 2; older runs carry no SHA in their name. Read-only.
- **Phase labels.** `uv run python -c "import sys; sys.path.insert(0, 'scripts/ci'); from phase import phase_of; print(phase_of('2026-12-10T14:33:53Z'), phase_of('2026-12-10T14:33:54Z'))"` prints `3 4`; the generated table has a
  row per phase, and the PRs of its Phase 4 row equal the rows with `merged_at` from the phase 4 start up to the
  next start. A new phase needs no code change and applies to all rows at the next generation; `metrics-backfill.py` rewrites the
  stored `phase` on its next run. Phase 5 starts at 2026-12-11T11:06:25Z; `phase_of` of that time prints 5.
  Phase 6 starts at 2026-12-19T09:15:42Z; `phase_of` of that time prints 6.
  Phase 7 starts at 2026-12-28T14:29:23Z; `phase_of` of that time prints 7, one second earlier prints 6.
- **Phase 7 split.** Run the generator on a `metrics.jsonl` with one row merged at 2026-12-28T14:29:22Z and one at
  14:29:23Z, with `--root` set to a copy of the repo; `docs/experiment.json` there has 1 PR in phase 6 and 1 in phase 7.
- **Derived starts.** `GITHUB_REPOSITORY=<owner>/<repo> python3 scripts/ci/phase-starts.py > /tmp/s.json` prints one
  entry per phase after the last one in `PHASE_STARTS`, or `[]` when there is none. To see them applied, put
  `[[8, "<a time>"]]` in `/tmp/s.json`, then with copies of `metrics.jsonl` and `tokens.jsonl` from `agent-data`:
  `MLC_PHASE_STARTS=/tmp/s.json python3 scripts/ci/metrics-backfill.py <copy>` moves rows merged from that time to
  phase 8, and `MLC_PHASE_STARTS=/tmp/s.json python3 scripts/ci/phase-report.py <copy> --tokens /tmp/t.jsonl` prints
  rows 5 to 8 with cost per agent. With `MLC_PHASE_STARTS=/nonexistent` the same command warns and counts phase 8
  under 7. Read-only calls to GitHub.
- Record each with `mlc-verify http /health health-ok` as the agent baseline; the generator never touches `live_mode`.

## Gotchas

- `fix_rounds` compares the commit author date (the builder's clock) with the verdict time (GitHub's clock); a
  skewed builder clock can move a commit written close to a verdict into the neighbouring round.
- Cost per agent comes from the `agents` field of each row; a row shows zero until its token rows are exported and a later merge backfills it (see `token-export.md`).
- Never edit between the `phase-report:start` and `phase-report:end` markers in `README.md`.
