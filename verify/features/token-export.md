# Agent token export

Once a day the Windows PC appends one row per finished lead, builder, tester or reviewer run to
`tokens.jsonl` on branch `agent-data`, so the cloud auditor can see usage. Re-runs never duplicate rows.

## Sub-features

- `tokens-rows` each row has run_id, date, timestamp (ISO UTC to the second; session end, or CI run start), role, issue, pr (both filled from the repository's PR list when known), model, effort, turns, tokens, cache_read_tokens, input_tokens, output_tokens, cache_write_tokens, cost_usd (lead and builder: token split times model price; tester and reviewer: CI `total_cost_usd`).
- `tokens-effort` a row's `effort` is the `--effort` of the run (CI log) for tester and reviewer, the one `start-builder.ps1` launches with for builders, and `medium` for lead rows.
- `tokens-lead` a Lead session is any chat of the repo or its worktree folders whose title starts `[mlc:lead]` or `lead:phase`, or whose first prompt does, or says `You are the lead agent`. Messages copied into a resumed chat count once. `agent-tokens.py` reports `lead.by_phase` and `builder.by_phase` (`tokens` and `sessions` per phase, by message timestamp, with the derived starts of `phase-report.md` `report-starts`). A lead row never carries an issue.
- `tokens-repo` rows of a `Mascotte33/Moonlight` builder carry `repo`, link to that repo's PRs and are left out of this repo's PR metrics; `agent-tokens.py` lists them in `builder_by_issue` as `Moonlight#n`. Rows without `repo` belong to this repo.
- `metrics-phase` every `metrics.jsonl` row has `phase`; old rows are backfilled on the next merge.
- `metrics-agents` a merged PR's row has `issue`, `agents` (per role: runs, token split, cost_usd, models, efforts), `agent_runs`, time (`issue_to_merge_s`, `queue_s`, `ci_wait_s`, `verdict_wait_s`), size (`files_changed`, `lines_changed`, `acceptance_criteria`) and `escalation` (`rung` 0 to 3, `outcome`).
- `metrics-agents-late` each merge also fills `agents` and `agent_runs` of earlier rows whose token rows were exported after they merged.
- `metrics-retry` a rejected or concurrent push to `agent-data` is tried up to 3 times, each on a freshly fetched branch; a PR that already has a row gets no second one; after 3 failed pushes the `Retro data` run fails.
- `metrics-missing` each merge also adds rows for PRs merged in the last 14 days that have none (`pr-metrics.py --missing`); a PR that cannot be read is a `::warning::` in the run and is tried again on the next merge. A failed or hung (120 s) issue, commit or workflow-run lookup also counts as unreadable here, so no partial row is stored; an issue answered with 404 or 410 does not.
- `metrics-lookup` for the PR that just merged, a failed or hung issue, commit or workflow-run lookup leaves those fields out and the row is still pushed.
- `metrics-no-branch` when `origin/agent-data` is absent after the fetch (failed fetch, or no branch yet) the catch-up is skipped with a `::warning::`; the merged PR's row is still pushed.
- `metrics-report` `python3 scripts/ci/phase-report.py metrics.jsonl [--tokens tokens.jsonl]` prints per phase and per day: PRs, first-run green, fix rounds, blocking, functional FAIL, cost per agent. Token rows are split between phases by `timestamp`; rows with only `date` count from that date. No model.
- `metrics-quality` `python3 scripts/ci/quality-measures.py metrics.jsonl [--direct direct-changes.jsonl] [--inbox DIR] [--lessons docs/lessons.md]` prints per phase and per day: human interventions (PR comments plus direct changes, by reason), blocking finding types (safety, tests, style, docs/feature map, other, from `finding_types` in the row), infra failures (inbox `.msg` events, including `done/`: INFRA, wsl, usage, gh, postman), lesson repeats (class-level proxy: a later finding of the same class as a lesson, `other` excluded), post-merge fixes (a later `fix`/`revert`/`hotfix` PR whose title names the earlier PR as `#n` within 7 days; fixes that name an issue instead are not matched). A measure with no source prints `unknown`, never `0`. No model.
- `tokens-idempotent` a second run adds 0 rows.
- `tokens-no-text` rows carry no prompt or transcript text.
- `tokens-task` Task Scheduler runs `Moonlight Control Token Export` daily at 03:00.
- `tokens-ensure` each postman run calls `ensure-agent-tasks.ps1`, which registers any missing agent task (panel, postman, token export, WSL, watchdog); it never touches one that exists, disabled or not. Output and errors go to `%LOCALAPPDATA%\moonlight-control\ensure.log`.
- `tokens-stale` when the last commit of `tokens.jsonl` on `agent-data` is older than 24 h plus the export's 30 min time limit, or there is none, the postman sends one `postman | tokens | TOKENS-STALE | reason` per outage (`tokensStale` in `postman.json`). A failed read sends nothing and keeps the flag.

## How to get to it (user POV)

- `python3 scripts/agents/export-tokens.py` (add `--dry-run` to print rows instead of pushing).
- `tokens.jsonl` on branch `agent-data`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. The export needs no bot, it only reads local session logs.

- **Row building.** Run `uv run pytest -q tests/test_token_export.py`; all pass.
- **Lead sessions.** Run `python3 scripts/agents/agent-tokens.py > /tmp/u.json` on the PC (needs `/mnt/c`); `lead.runs` is above 0 and `lead.by_phase` has an entry with tokens for every phase that had a Lead chat.
- **Task and staleness watch.** Run `uv run pytest -q tests/test_functional_postman_tokens.py` (pwsh required); all pass. On the PC, one postman run after a merge makes `Get-ScheduledTask 'Moonlight Control Token Export'` succeed.
- **Idempotent publish.** The tests publish twice into a local bare repository and assert the second run adds 0 rows.
- **Metrics fields and report.** Run `uv run pytest -q tests/test_phase_metrics.py`; all pass. Run `uv run pytest -q tests/test_pr_metrics.py`; it runs the backfill command of `retro-data.yml` on sample rows. For real data, run `python3 scripts/agents/export-tokens.py --dry-run > /tmp/t.jsonl`, then `python3 scripts/ci/metrics-backfill.py <copy of metrics.jsonl> /tmp/t.jsonl`; rows of agent-built PRs gain non-empty `agents`. Then `git show origin/agent-data:metrics.jsonl > /tmp/m.jsonl && python3 scripts/ci/phase-report.py /tmp/m.jsonl`; the per-day rows for 24 to 30 Nov match the README phase 1 table. Run `python3 scripts/ci/quality-measures.py /tmp/m.jsonl`; `infra failures` prints `unknown` for phase 1 and `finding types` prints `unknown N` for rows without `finding_types`, never `0`. Run `uv run pytest -q tests/test_quality_measures.py`; all pass.
- **Retry and missing rows.** Run `uv run pytest -q tests/test_retro_data_push.py`; it runs the last step of `retro-data.yml` against a local bare repository that rejects pushes or gains a commit mid-push; all pass. For real data, with `git show origin/agent-data:metrics.jsonl > /tmp/m.jsonl` and `tokens.jsonl` the same way, `GITHUB_REPOSITORY=<owner>/<repo> python3 scripts/ci/pr-metrics.py --missing /tmp/m.jsonl /tmp/t.jsonl <any merged PR>` prints only PRs merged in the last 14 days that have no row, normally nothing.
- **Broken lookups and absent branch.** Run `uv run pytest -q tests/test_pr_metrics.py tests/test_retro_data.py`; the first breaks each optional lookup with a timeout or an API error, the second runs the steps of `retro-data.yml` against a local repository without a fetchable `agent-data`; all pass.
- **Repo tag.** Run `uv run pytest -q tests/test_moonlight_builder_tokens.py`; all pass.
- **Safety.** Run `mlc-verify http /state tokens-state`; `live_mode` is `false` and the export did not touch the bot.

## Gotchas

- Unpriced models (Haiku) get `cost_usd` null. Prices are in `scripts/agents/model_price.py`; they match the published price list of 2026-12-28, with every cache write priced as a 1-hour write, so costs are estimates. Rows exported before that date priced Opus 5.5 at the old, wrong rates. Builder rows join a PR by issue number, so a PR merged before the daily export has no builder cost until the next merge after the export. If an issue has two merged PRs, its builder cost counts in both.
- No `tokens.jsonl` on `agent-data` means the export never ran: check the scheduled task exists (`Get-ScheduledTask 'Moonlight Control Token Export'`) and `ensure.log`; the postman registers a missing task itself.
- A new task first runs at the next 03:00, so one `TOKENS-STALE` right after the install is expected.
- A day with no finished agent run adds no row and no commit, so it also reports `TOKENS-STALE`.
- Escalation rung is derived: fix rounds capped at 2, 3 with the `needs-human` label.
- A new phase starts with the first issue of its `Phase N` milestone, with no code change. An issue filed early for the next milestone starts that phase early.
- `agent-tokens.py` fetches `agent-data` for the starts; without git credentials it uses the last fetched copy and says so on stderr.
- A Lead chat is exported once, after its first quiet hour: tokens it spends after that are not in `tokens.jsonl`, and its whole row falls in the phase it ended in. Use `lead.by_phase` for the Lead's cost per phase. Subagent transcripts are not counted as Lead tokens.
- Sessions quiet for under an hour are treated as unfinished and skipped until the next run.
- Tester and reviewer rows have `null` tokens: CI logs only report turns.
- CI runs that report no turns are remembered in `skipped-ci-runs.json` next to the clone and not re-fetched.
- A CI run whose log fetch fails is not recorded and is retried on the next export.
- `tokens-export.log` lines carry `exit=<code>`, and the scheduled task exits with that code.
