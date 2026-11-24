# Weekly progress GIF

A scheduled workflow records a ~30 s terminal GIF of the fake stack: `/state` changing while the bot
hunts, then an estop and the firmware releasing all inputs. The owner watches growth week by week.

## Sub-features

- `gif-record` the tape shows `/state` changing during a hunt, then `estop`, then `X` answered `OK`.
- `gif-publish` the GIF lands on branch `agent-data` as `progress/YYYY-MM-DD.gif`, newest 12 kept.
- `gif-safe` everything stays on 127.0.0.1 and `live_mode` stays false.

## How to get to it (user POV)

- Actions tab, workflow "Progress GIF": runs Sunday 07:00 Europe/Warsaw or via "Run workflow".
- The GIF is also a run artifact named `progress-gif`; the newest is on `agent-data` under `progress/`.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. The recording itself needs `vhs`, so it is proven in CI.

- **Tape content.** Launch `hunt`. Run `mlc-verify http /state progress-before`, then
  `mlc-verify cmd estop progress-estop`, then `mlc-verify http /state progress-after`.
  Before: `snapshot.bot.state` is `running`; after: `stopped`; `live_mode` is `false` in both.
- **Release on stop.** Run `mlc-verify serial progress-fw P "D shift+w" X`. Replies `PONG`, `OK`, `OK`.
- **Publishing and pruning.** Run `uv run pytest -q tests/test_progress_gif.py`.

## Gotchas

- The cron fires at 05:00 and 06:00 UTC; a gate step lets only the 07:00 Warsaw run through.
- Pull-request runs only record and upload the artifact; they never push to `agent-data`.
- The dashboard recording is skipped until `dashboard/` exists.
