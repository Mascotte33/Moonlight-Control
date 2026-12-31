# Panel Board tab

The owner sees the GitHub project board (Status columns and their cards) in the local panel.

## Sub-features

- `board-columns` every Status column is shown with its cards (number, title link, labels, agents); empty columns read "Empty".
- `board-agents` each card lists the agents on it: a running builder by issue number, tester and reviewer by the PR branch `claude/issue-N`; states working, waiting, ok, fail. Done shows 5 cards and "+N more"; all columns fit the page width; the Board tab uses the full window width with roomy cards.
- `board-error` when the board call fails the snapshot still builds and the tab shows "Board not refreshed: <reason>, showing the last good board from YYYY-MM-DD HH:MM" above the last good board (its local read time, `read_at`), or "Board unavailable: <reason>" when there is none. A board cut short by paging reads "Board shown in part: board is incomplete, more pages exist".
- `panel-stale` when a GitHub read fails, `write-panel.ps1` keeps the last good `panel-data.js` and `status.json`, adds `stale` (reason, since) and the panel shows a red banner "data from HH:MM, GitHub unreachable: <reason>"; the next good run clears it.

## How to get to it (user POV)

- Open the panel (`scripts/agents/open-panel.ps1`, served on 127.0.0.1) and click the Board tab, or open `panel.html#board`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `pwsh` is installed.

- **Columns.** Build `<cache>/board.json` with `pwsh scripts/agents/board-snapshot.ps1 -Json <graphql json> | ConvertTo-Json -Depth 6`,
  then run `mlc-verify panel <cache> board-columns`; a `board.json` in the cache selects the Board tab. The PNG shows Todo, In Progress and Done, including empty ones.
- **Failure.** Build `board.json` with `-Failure "gh api graphql exit code 1"` and run `mlc-verify panel <cache> board-error`.
  The PNG shows the error line and no columns.
- **Cut short and kept.** Set `hasNextPage` to true in the GraphQL json for "Board shown in part"; for the kept board, add `columns` and the error "... from YYYY-MM-DD HH:MM" to `board.json`.
- **Stale.** Write `<cache>/stale.json` as `{"reason":"gh api exit code 1","since":"2026-11-30T10:00:00+01:00"}` and run `mlc-verify panel <cache> panel-stale`.
  The PNG shows the banner above the tabs.

## Gotchas

- Issues, PRs, merged PRs, checks and milestones are read through REST (`gh api repos/{owner}/{repo}/...`); only the board is GraphQL. PR checks count check runs only, not commit statuses; the stale reason carries the first line of gh stderr. Stale data never replaces good data with empty data.
- The board comes from `get-board.ps1` (GraphQL on project `PVT_kwHOBhKdj84BtT28`); `status-snapshot.ps1` falls back to "Board not loaded".
- Items with no Status land in a "No Status" column; draft items without an issue or PR are skipped.
- `get-board.ps1` reads every page of board items (`gh api graphql --paginate --slurp`); `board-snapshot.ps1` accepts one page or a list of pages.
