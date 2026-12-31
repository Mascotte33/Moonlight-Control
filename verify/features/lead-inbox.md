# Lead inbox watchdog

The postman tells the Lead when work stops moving, so nothing waits silently: a builder that exits gets READY or
STALLED, an INFRA verdict gets one tester rerun and a STALLED 30 min later, and an idle inbox with work queued sends a HEARTBEAT.

## Sub-features

- `inbox-ready` a builder exit with a ready PR sends `builder | issue #n | READY`.
- `inbox-stalled-exit` a builder exit with no PR, or a draft PR, sends `STALLED`.
- `inbox-done-issue` a builder exit for a closed issue, or one with a merged `claude/issue-n` PR (among the 100 last
  updated closed PRs), never sends `STALLED`. Every poll `done-issues.ps1` also removes `in-progress` from such
  issues (REST only). If GitHub cannot say whether the issue is done, the exit stays in `finished` and is judged on a
  later poll.
- `inbox-outage` an exit seen while `gh` fails is kept in `postman.json` `finished` and sent once on the next good poll.
- `inbox-answered` a new issue comment from the owner's account on an open `needs-human` issue or PR is sent once as
  `owner | ref | ANSWERED | first line | comment url` (REST only). Comments starting `[mlc:` are agent comments and are
  ignored. An item seen for the first time reports the comments made after its `needs-human` label; on the first run
  with no `answered` state it only records the newest comment. A failed `gh` read keeps the last seen id. Answers must
  be issue comments: PR review bodies and inline review comments are not read.
- `inbox-infra` `FUNCTIONAL-TEST: INFRA` or `REVIEW: INFRA` reruns CI (and with it the missing agent) once per head, then
  `STALLED` after 30 min without a verdict, naming the tester, the reviewer or both. With the other verdict missing,
  the rerun waits while a review or functional-test run for the head is live (see `inbox-no-verdict`). INFRA starts no builder and never
  merges; a `FAIL`, `CHANGES-REQUESTED`, red CI or conflict beside it still does start one.
- `inbox-no-verdict` green CI with a verdict missing reruns CI once per head and sends `STALLED` (`CI green but no
  verdict, CI rerun`). `get-ai-runs.ps1` finds the review and functional-test runs by the head sha at the end of the
  run name (their `headSha` is main's). While one is queued or in progress, or `gh run list` fails, nothing is rerun,
  whatever the age of the commit. Both finished reruns at once; runs that never started (none, or only skipped) wait
  30 min from the newest CI job's `completedAt`. A listing still failing 30 min after that sends one `STALLED` per
  head and reruns nothing.
- `checkout-follows-main` the live checkout follows origin/main; a dirty checkout or failed fetch sends one
  `checkout FAILED` per outage.
- `inbox-verdicts` postman reads verdicts with `verdict.py` (shared rule, see pr-ai-checks `verdict-rule`) from
  REST comments, so a quoted "Merge needs FUNCTIONAL-TEST: PASS", an untrusted author or a missing SHA marker
  never merges. Fallback markers (`tester-fallback-sha`, `reviewer-fallback-sha`) still count for their head. An
  unknown verdict value sends `STALLED` once per head and blocks the merge. Postman only accepts verdicts marked
  for the exact `headRefOid`, whatever the comment time; it never walks back over bot commits, because
  `pr-gate.sh` (pr-ai-checks `gate-decision`) already carries a still-valid verdict onto every new head.
- `comments-flattened` postman reads PR comments through `flatten-pages.ps1`, which flattens `--slurp` pages at any
  nesting depth, so a green PR with a matching APPROVE and PASS is merged in one run (Windows PowerShell 5.1 too).
- `polling-rest` the postman and `start-builder.ps1` poll GitHub only through `gh api repos/...` (REST):
  `get-open-prs.ps1` builds the open PR list (pulls, commits, comments, check-runs), merge is
  `merge-gate` (`PUT pulls/N/merge` then branch delete), update-branch and the needs-human issue list are REST too, so the
  shared GraphQL budget is spent only on `gh project` calls. A failing PR list exits the run with 1; a failed merge
  keeps the branch.
- `board-sync-cache` `board-sync.ps1` reads issues over REST and hashes issues, PRs and running builders into
  `boardSig` in `postman.json`; unchanged state skips every board read, a failed sync clears the hash so the
  next run retries.
- `merge-gate` `scripts/ci/merge-pr.ps1 -Pr <n> [-Head <sha>]` is the one merge path of the postman and the Lead. It
  squash merges only an open, non-draft PR without `needs-human` whose head SHA has green CI (the `ci-colour.ps1`
  rule), `REVIEW: APPROVE` and `FUNCTIONAL-TEST: PASS` or `SKIPPED` (the `verdict.py` rule). It sends the judged SHA
  with the merge, so a head that moves in between is refused by GitHub, then deletes the branch. Anything else,
  including a failed `gh` read, exits 1 with `merge-pr: PR #n not merged: <reason>`. Builders are denied running it.
- `escalation-policy` `escalation.ps1` is the pure rule (plain data in, `set`, `actions` and `need` out; no gh,
  wsl or files) and `postman.ps1` only runs what it returns. Per PR: green with APPROVE and PASS/SKIPPED and no
  `needs-human` merges; an unknown verdict stalls once per head; a branch behind main is updated only when the
  head has APPROVE and PASS/SKIPPED, no `needs-human`, no conflict and CI is red or absent (green merges
  without an update; a failed update falls back); red climbs the ladder once per head (rung 1 and 2 start fix rounds, rung 3 asks for
  a split, rung 4 for `blocked`), a conflict alone gets rebase round 3 without climbing, a lead branch gets
  `FAILED ... fix it yourself`. Per builder exit: 0 is finished, the first crash restarts the same round, the second
  climbs. `ci-colour.ps1` is the one CI colour rule (none, running, red, green; any completed non-success
  conclusion such as CANCELLED is red) used by the postman, the merge gate and the panel PR cards. It ignores the
  `functional-test` and `review` commit statuses (the verdicts are judged from the comments, so INFRA reruns instead
  of starting a fix round), and drops a CANCELLED or FAILURE run that a later or still unfinished run of the same
  workflow and job on the same commit replaced (the `python` gate runs with `always()`, so a cancelled CI run ends it as
  FAILURE). A FAILURE in the newest run, a cancelled or failed run with no such run, and any other conclusion that is
  not a success stays red. While a workflow run is being rerun (`run_attempt` above 1, not completed),
  `get-open-prs.ps1` marks its checks `rerunning` and they count as running, including the old `python` FAILURE that
  GitHub replaces only after `python-tests` end; no fix round starts until the rerun ends red. The panel PR cards follow the
  same rule: `write-panel.ps1` marks `rerunning` too, so a failed check being rerun shows CI running, not red.
- `postman-deadline` a postman pass always ends. The decision loop of one PR runs at most 8 rounds, then sends
  `postman | PR #n | STALLED | decision loop hit 8 rounds, ...` once per head and moves on. `deadline.ps1` ends the
  pass and its children, except the `wsl.exe` builders and auditor it started, 480 s after the start (under the
  task's 10 min limit) and sends
  `postman | run | STALLED | pass still running after 480 s, ended`. `run-hidden.vbs` starts PowerShell with
  `-NonInteractive`, so a prompt fails instead of waiting. Issue state is added to `postman.json` with
  `PSObject.Properties.Add`, never `Add-Member`, which reads numbers such as 256 as a member type and prompts.
- `postman-watchdog` `watchdog.ps1` (Task Scheduler, every 5 min, no model) reads the "Moonlight Control Postman" task and
  alerts once through `notify-user.ps1` when it is missing, disabled, last run over 11 min ago (ExecutionTimeLimit 10 min + 1 min trigger) or failed in two
  consecutive checks; state in `%LOCALAPPDATA%\moonlight-control\watchdog.json`; one "recovered" notice clears it.
  The pure rule is `Get-WatchdogDecision` in `watchdog-decision.ps1`; `install-watchdog-task.ps1 -Force` is idempotent.
- `inbox-heartbeat` `wait-inbox.ps1` prints `HEARTBEAT` after 30 min with no messages, never while paused, never
  before waiting messages. It keeps waiting while no open `agent-ready` issue without `in-progress` exists, and
  still beats when GitHub cannot be read, including a read with no answer after 20 s. The read never delays a
  message. Limit: only Moonlight-Control `agent-ready` issues count, so pending retros, phase planning and work in
  Mascotte33/Moonlight start no heartbeat; they wait for the next inbox message.
- `lead-rotate` each postman run `lead-rotate.ps1` asks `lead-session-tokens.py` (in WSL) for the token total of the
  most recently written Lead chat (live transcript, same counting as the token rows; copied history of a resumed chat
  counts). Above 8M it sends one `postman | lead | ROTATE | session <title> is at <n>M tokens; ...` per session id
  (the last 20 ids are kept in `postman.json` `rotated`). A failed read is skipped and retried on the next run.
- `board-dispatch` each postman run starts builders for the top `Ready` issues on project board 1 while fewer
  than 2 builders run, moves them to `In progress` and sends `dispatcher | issue #n | READY`. An issue without
  `## Acceptance criteria`, a test or `## Files` goes back to `Backlog` with `SKIPPED`; so does one whose `## Files`
  section lists a path under `.claude/` (builders may not write there; the reason names it). `claude-scope.ps1` is the
  one rule, also used by `board-sync`, so a refused issue is not promoted again. An issue whose `## Files` lists both a
  `scripts/` or `src/` path and an `infra/ansible/roles/` path, or more than 8 files, also goes back to `Backlog` with
  `SKIPPED | too big, ...; ask the Lead to split it` and no builder (`oversize-scope.ps1`, also used by `board-sync`). An issue whose builder already runs, or of a repo other than
  this one and `Mascotte33/Moonlight`, is skipped; a failed board move starts nothing. "Top" is the board order of its `Ready` items (first 50), read with one small GraphQL query each minute; `gh project item-list` is too dear for that (it used up the hourly GitHub limit and froze the panel).

- `moonlight-builder` a `Ready` issue of `Mascotte33/Moonlight` on board 1 starts a builder in the same two slots,
  only while that repo has a `safety-critical` label (else `SKIPPED` and back to `Backlog`; unreadable labels wait
  for the next run).
  `start-builder.ps1 -Issue n -Repo Mascotte33/Moonlight` clones to `~/moonlight` in Ubuntu-24.04 when missing, works
  in `~/mlc-builder-mln` (branch `claude/issue-n`), with the same settings file (deny rules), model rule, effort and
  `--max-turns`; the agent definition comes from this repo through `--agents`. Everywhere else the builder is `mln`
  (logs, exit files, running list, `postman.json`) or `issue Moonlight#n` (prompt, messages). Crashes restart it in
  Moonlight. On exit `other-repo-exits.ps1` sends `READY` or `STALLED` from that repo's PRs. The postman does not run
  fix rounds for verdicts, merge, or sync the board for Moonlight; the panel does not list these builders.

- `board-sync` each postman run, after listing open PRs, `board-sync.ps1` moves every issue to its true status from
  one rule table (first match wins; a second run changes nothing; a failing `gh`, or a list that reaches 1000 items, stops at the first failure (the next run completes it) and sends one
  `postman | board | FAILED` per outage, `boardDown` in `postman.json`):

  | Rule | Move |
  | --- | --- |
  | issue closed | any -> Done, never moved back out by the postman |
  | open, no status or not on the board (added first) | -> Backlog |
  | open, `blocked` or `split`, no open PR, no running builder, not in Done | any -> Backlog |
  | open, `blocked` or `needs-human`, in Ready | Ready -> Backlog (never Ready or In progress) |
  | open non-draft PR for the issue | In progress -> Review |
  | PR closed unmerged or back to draft, issue open (skipped when 20 open PRs may be truncated; `postman.ps1 -PrListLimit` sets that 20, so the test uses 2) | Review -> In progress |
  | `agent-ready`, not `machine`/`blocked`/`needs-human`, has `## Acceptance criteria`, a test mention and `## Files` with no `.claude/` path | Backlog -> Ready, oldest first, at most 3 in Ready |
  | dispatcher (`board-dispatch`) | Ready -> In progress, or back to Backlog when sections are missing or `## Files` lists `.claude/` |

  Closed issues missing from the board are not added.
- `done-24h` the panel hides Done items whose `closedAt` is over 24 h old (`$doneWindowHours` in
  `board-snapshot.ps1`); they stay on the board itself. Done items without `closedAt` stay visible.

- `wsl-failed` if a WSL call (running builders, exit files) exits non-zero or takes over 30 s, the postman kills
  it, sends one `postman | wsl | FAILED | <reason>` per outage, keeps its state and exits 1; nothing is dispatched, merged or judged until WSL answers (the usage lookup
  counts as a WSL call). Exit files are moved to `.exit.taken` when read (scripts/agents/read-exits.sh, exit 0 also when there are none) and deleted only after their codes are handled and the state is saved, then builders are restarted; a failed delete counts as an outage and leaves the state unchanged.
  Only lines matching `^\d+$` (running) or `^(ml)?\d+ -?\d+( limit:\d*( fallback)?| refused:\d+)?$` (exits) are used.
- `usage-limit-pause` (no usable fallback token) `read-exits.sh` marks an exit whose builder log's last `result` has `usage_limit_reached` or
  `api_error_status` 429 as `<n> <code> limit:<resetsAt>` (reset from the last `rejected` `rate_limit_event` since the
  log's last `START`, empty when there is none). The postman counts no crash for it. A future or empty reset sets
  `pausedUntil` (empty: one hour), keeps the issues in `limited` and sends one `postman | usage | PAUSED`; until then
  nothing starts and PR merges, verdict handling and READY/STALLED messages also wait. Once the pause has passed, or at
  once when the reset is already past, it restarts each limited issue at its current rung. Other exits in the same batch
  keep their ladder decision: only their builder start waits, their messages are sent. A failed `.taken` removal keeps
  no pause and sends no PAUSED until a later run succeeds. The pause end and its text (`pauseNote`) are saved before the
  `.taken` files are removed, so a run killed after that keeps the pause and the next run sends the `PAUSED`.
- `builder-fallback-login` with a token (`claude setup-token`) in WSL at `/root/.config/mlc/builder-fallback-token`
  (mode 600), a main-login limit no longer pauses the postman: limited builders resume and new ones start on the
  fallback login, merges, verdicts and messages go on, and one `postman | usage | FALLBACK` is sent. Main is used again
  after its reset. Just before the first launch of a run, `probe-fallback.sh` makes one minimal request on the fallback;
  at 80% or more of its five-hour or weekly window nothing starts there until that window resets (an unreadable answer:
  15 min, and `PAUSED` says `main login limited, fallback could not be checked`). Both limited: pause until the earlier
  reset, one `PAUSED`. A launch refused after a PR decision keeps its round (`heldRound` of the issue in `postman.json`),
  so a rebase round (3) comes back as a rebase round. A refused token (401 or 403, in the probe or in a
  running builder: `<n> <code> refused:<start>`) sends one `FAILED`, counts no crash and is not tried again until the
  file changes. No, empty or unreadable file: `usage-limit-pause` as above. `postman.json` `logins` keeps the reset
  times; the log's START line names `main` or `fallback`, `read-usage.sh` skips fallback events, and fallback logs
  show `[fallback-token]` in place of the value. The weekly auditor waits while main is limited.
  Claude Code 2.1.358 keeps `CLAUDE_CODE_OAUTH_TOKEN` out of its tool subprocesses by itself; a root builder can still
  read it in `/proc` or in the file. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` is not set: without `bubblewrap` Claude does
  not start, and with `bubblewrap` and `socat` its sandbox failed under WSL and ran no command.
- `fresh-fix-round` `start-builder.ps1 -Round 1`, `2` or `3` starts a new session (no `--continue`). The prompt names
  the issue; `round-context.py` adds on stdin the open PR, the verdict comments by trusted bots since the last builder
  push (if none, the newest earlier ones; for Moonlight also owner comments) and `git diff` of the last builder
  session's pushes (from the `update by push` reflog of `origin/claude/issue-n`; the whole branch when none is
  recorded). The context starts with why the round started: merge conflict, `REVIEW: CHANGES-REQUESTED` or
  `FUNCTIONAL-TEST: FAIL` on the PR head, and red CI with the failed job names and the last 60 lines (at most 4000
  characters) of up to 4 failed logs, marked as data; an unreadable log gives its `gh run view` command. The round 1
  and 2 prompts of this repo leave NON-BLOCKING findings out (they become a follow-up issue). Long comments and diffs are cut with the command to read the rest. A failing `gh` still starts the round
  and says what is missing. Round 0 restarts (crash, usage limit) still `--continue`. The prompt file stays in
  `~/mlc-builder-n.context/prompt.md`.
- `quiet-output` `builder-status.sh` cuts each `LAST` line to 400 chars; `require-*-verdict.sh` print no comment URL on success, and gh errors still show in full.

## How to get to it (user POV)

- https://github.com/users/Mascotte33/projects/1 (board columns).
- The Lead chat's background `wait-inbox.ps1` output, and `%LOCALAPPDATA%\moonlight-control\inbox`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. The postman runs against a fake `gh`, so the proof is the test suite;
  the bot is only checked to be untouched.

- **All cases.** `uv run pytest -q tests/test_functional_postman_*.py` (PowerShell 5.1 or pwsh required).
- **Hang protection.** `uv run pytest -q tests/test_functional_postman_hang.py`: open PRs of issue 256, the round cap
  and a hung pass.
- **Finished issues.** `uv run pytest -q tests/test_functional_postman_done_issues.py`: no `STALLED`, label released.
- **Merge gate.** `uv run pytest -q tests/test_merge_pr.py` runs `merge-pr.ps1` against a fake `gh`: red CI, a
  missing verdict and the passing case.
- **By hand.** `powershell -File scripts/ci/merge-pr.ps1 -Pr <n>` from the repo checkout (Lead or owner only).
- **Escalation policy.** `uv run pytest -q tests/test_escalation_policy.py` drives `escalation.ps1` and
  `ci-colour.ps1` with plain data and an empty `PATH`, including the PR #388 rollup (INFRA status, replaced cancelled
  run).
- **Missing verdict.** `uv run pytest -q tests/test_postman_ai_runs.py` runs the postman on a day-old commit whose AI
  runs are queued, running, finished, skipped or absent (pwsh required).
- **Lead rotation.** `uv run pytest -q tests/test_functional_postman_lead_rotate.py`: 7.9M sends nothing, 8.1M sends
  one `ROTATE`, the next run none. On the PC, `wsl -d Ubuntu-24.04 python3 scripts/agents/lead-session-tokens.py`
  prints the current Lead chat's total.
- **Fallback login.** `uv run pytest -q tests/test_functional_builder_fallback_login.py
  tests/test_functional_fallback_followup_522.py` (pwsh required, fake token only).
- **Fresh fix rounds.** `uv run pytest -q tests/test_functional_builder_continue.py` (pwsh required).
- **Round reason and reruns.** `uv run pytest -q tests/test_escalation_policy.py -k "round or rerun"`.
- **Moonlight builders.** `uv run pytest -q tests/test_moonlight_builder_launch.py tests/test_moonlight_builder_postman.py`.
- **Safety.** `mlc-verify http /state lead-inbox-state`; `live_mode` is `false`.

## Gotchas

- `board-sync` reads only this repo, so a Moonlight card stays `In progress` after its PR merges or its issue
  closes: move it to `Done` by hand.
- Moonlight is cloned with plain `git` over HTTPS. If that repo becomes private, Ubuntu-24.04 needs the
  `gh auth git-credential` helper, else the builder exits non-zero before starting.
- Nothing posts `FUNCTIONAL-TEST: INFRA` until the tester infrastructure verdict lands (PR #61).
- A `postman.json` from an older postman with `infraHead` but no `infraAt` restarts the 30 min clock.
- Each postman run first calls `update-checkout.ps1`: `git fetch -q origin`, then `git switch -q --detach origin/main`
  when `git status --porcelain` is empty, whether HEAD was detached or on a branch. It never resets, cleans or stashes,
  and does nothing when the postman's folder is not the toplevel of its own git repo (asked of git via
  `--show-prefix`, so a symlink, junction or other letter case still updates).
- A dirty checkout is not moved and sends `postman | checkout | FAILED | dirty checkout, N files changed, running <sha>
  not origin/main` once per outage (`checkoutDirty` in `postman.json`).
- A failed fetch is not moved and sends `postman | checkout | FAILED | git fetch failed: <reason>` once per outage
  (`checkoutFetchFailed`); the rest of the run (merges, inbox) still happens. A failed switch (e.g. a stale
  `index.lock`) sends `postman | checkout | FAILED | git switch failed: <reason>` once (`checkoutSwitchFailed`).
  All flags reset after a clean update. Credentials in a URL are dropped from the reason.
