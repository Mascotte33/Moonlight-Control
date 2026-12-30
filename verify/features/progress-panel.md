# Panel Progress tab

The owner sees project progress at a glance in the local panel: which features exist, the latest
proof for each, and what each merged PR made work.

## Sub-features

- `progress-features` one row per file in `verify/features/` with status done, in progress or missing, and its PR.
- `progress-evidence` newest request/response summary per feature, with PNG thumbnails when the evidence has them.
- `progress-timeline` merged PRs newest first with date, title and tester verdict (PASS, FAIL, SKIPPED), read
  with the `verdict.py` line grammar: only a `FUNCTIONAL-TEST:` at a line start counts, quoted text does not.
- `panel-verdicts` the status panel's tester and reviewer columns come from `verdict.py` for the PR head
  (trusted author, SHA marker); `INVALID` marks an unknown value and is listed as a reason on the PR.
- `phase-cards` the current phase and whole project cards sit above the tabs, so every tab shows them; all phases are on the first tab, "Phases and agents".
- `phase-task-rows` a phase with many tasks wraps them onto several rows, so the page never scrolls sideways,
  on a desktop or a phone.
- `phase-task-state` each open task under "Phases and tasks" reads in progress (label `in-progress` or an open builder PR),
  blocked (label `blocked`) or not started; closed tasks show a green check.
- `panel-machine-needs` open `machine` issues are counted on the Machine operator card (shown as Ready) and do not
  appear under "Needs you"; one with `needs-human` appears there once, with number, title and link.
- `progress-empty` with no evidence and no PRs the tab still renders.
- `panel-server` the every-minute panel task starts the local server when port 8765 is dead, so the page survives a restart.
- `panel-refresh` "Refresh now" rebuilds the data in the background: the page stays usable meanwhile, and clicks during a rebuild share it.
  A rebuild that crashes or runs over 5 minutes is stopped and the button says "Refresh failed, retry".
- `handoff-file` the same task writes `HANDOFF.md` (gitignored, repo root): phase, work in progress, PRs, queue and the
  last session's notes from `%LOCALAPPDATA%\moonlight-control\handoff-notes.md`, for any AI that takes over.

## How to get to it (user POV)

- Open the panel (`scripts/agents/open-panel.ps1`, served on 127.0.0.1) and click the Progress tab, or open `panel.html#progress`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `gh` is authenticated.

- **Empty.** Run `mlc-verify panel /tmp/mlc-panel-empty progress-empty`. The PNG shows the three sections;
  every feature reads "No evidence yet".
- **With evidence.** Run `mlc-verify http /health health-ok`, then copy `.verify-evidence/<run_id>` into a cache dir as
  `<cache>/pr-<n>/<run_id>/` and add `<cache>/pr-<n>/artifact.json` with `{"id": 1, "pr": <n>, "created_at": "<iso>"}`.
  Run `mlc-verify panel <cache> progress-evidence`. Agent health shows `GET /health` and its response.
- **Needs you.** Copy the `status.json` that `scripts/agents/write-panel.ps1` writes to `<cache>/snapshot.json` and run
  `mlc-verify panel <cache> panel-machine-needs`. The PNG shows the first tab.
- **Data only.** Run `uv run python scripts/agents/progress-snapshot.py <cache>`; the JSON holds `features` and `timeline`.

- **Server and handoff.** With nothing on port 8765, run `scripts/agents/write-panel.ps1` on the PC. `/panel.html` returns
  200 and `HANDOFF.md` carries the current time.
- **Refresh.** Click "Refresh now" and reload the page while it reads "Refreshing...": the page loads at once.

## Gotchas

- Status comes from the script: a file on main is done, an open PR touching it is in progress, an index link without a file is missing.
- Evidence is matched to a feature by the sub-feature IDs above, so name evidence files after them.
- The functional-test workflow uploads `.verify-evidence/` as `verify-evidence-pr-<n>`; `fetch-evidence.py` caches the newest per PR.
- Only `.json` and `.png` evidence is read; everything else in the artifact is dropped.
- The `tests/test_panel_refresh_*` server tests skip on Windows: they cannot prove there who owns the port (http.sys
  listens as the System process). They run on Linux with `pwsh`.
