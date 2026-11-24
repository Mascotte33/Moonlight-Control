# Agent token export

Once a day the Windows PC appends one row per finished lead, builder, tester or reviewer run to
`tokens.jsonl` on branch `agent-data`, so the cloud auditor can see usage. Re-runs never duplicate rows.

## Sub-features

- `tokens-rows` each row has run_id, date, role, issue, pr, model, effort, turns, tokens, cache_read_tokens.
- `tokens-idempotent` a second run adds 0 rows.
- `tokens-no-text` rows carry no prompt or transcript text.
- `tokens-task` Task Scheduler runs `Moonlight Control Token Export` daily at 03:00.

## How to get to it (user POV)

- `python3 scripts/agents/export-tokens.py` (add `--dry-run` to print rows instead of pushing).
- `tokens.jsonl` on branch `agent-data`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. The export needs no bot, it only reads local session logs.

- **Row building.** Run `uv run pytest -q tests/test_token_export.py`; all pass.
- **Idempotent publish.** The tests publish twice into a local bare repository and assert the second run adds 0 rows.
- **Safety.** Run `mlc-verify http /state tokens-state`; `live_mode` is `false` and the export did not touch the bot.

## Gotchas

- Sessions quiet for under an hour are treated as unfinished and skipped until the next run.
- Tester and reviewer rows have `null` tokens: CI logs only report turns.
- CI runs that report no turns are remembered in `skipped-ci-runs.json` next to the clone and not re-fetched.
- A CI run whose log fetch fails is not recorded and is retried on the next export.
- `tokens-export.log` lines carry `exit=<code>`, and the scheduled task exits with that code.
