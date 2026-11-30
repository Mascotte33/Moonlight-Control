# Panel Board tab

The owner sees the GitHub project board (Status columns and their cards) in the local panel.

## Sub-features

- `board-columns` every Status column is shown with its cards (number, title link, labels, agents); empty columns read "Empty".
- `board-agents` each card lists the agents on it: a running builder by issue number, tester and reviewer by the PR branch `claude/issue-N`; states working, waiting, ok, fail. Done shows 5 cards and "+N more"; all columns fit the page width; the Board tab uses the full window width with roomy cards.
- `board-error` when the board call fails the snapshot still builds, the board is empty and the tab shows "Board unavailable: <reason>".

## How to get to it (user POV)

- Open the panel (`scripts/agents/open-panel.ps1`, served on 127.0.0.1) and click the Board tab, or open `panel.html#board`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. `pwsh` is installed.

- **Columns.** Build `<cache>/board.json` with `pwsh scripts/agents/board-snapshot.ps1 -Json <graphql json> | ConvertTo-Json -Depth 6`,
  then run `mlc-verify panel <cache> board-columns`; a `board.json` in the cache selects the Board tab. The PNG shows Todo, In Progress and Done, including empty ones.
- **Failure.** Build `board.json` with `-Failure "gh api graphql exit code 1"` and run `mlc-verify panel <cache> board-error`.
  The PNG shows the error line and no columns.

## Gotchas

- The board comes from `get-board.ps1` (GraphQL on project `PVT_kwHOBhKdj84BtT28`); `status-snapshot.ps1` falls back to "Board not loaded".
- Items with no Status land in a "No Status" column; draft items without an issue or PR are skipped.
- Only the first 100 board items are read; past that the tab shows "Board unavailable: showing first 100 items" above the columns.
