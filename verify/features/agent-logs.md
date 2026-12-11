# Agent logs

The agent returns the last lines of the bot log so a user can see what the bot just did without a
shell on the machine. The file comes only from `MLC_LOG_FILE` on the agent; no request can name it.

## Sub-features

- `logs-default` returns the last 200 lines as `{"lines": [...], "truncated": false}`.
- `logs-lines` takes `?lines=N`, 1 to 2000; anything else (0, 2001, `abc`) is 422.
- `logs-tail-only` reads backwards from the end in 64 KiB blocks, at most 4 MiB; a longer tail is cut
  and `truncated` is `true`.
- `logs-partial` returns a last line that has no newline yet, and adds `"partial": true`; the key is
  absent when the file ends in a newline. A log that ends this way for good (bot killed mid-write) still
  shows its last line.
- `logs-utf8` replaces invalid UTF-8 with U+FFFD instead of failing.
- `logs-missing` is 404 when the file does not exist; 503 when `MLC_LOG_FILE` is unset or the file
  cannot be read.
- `logs-auth` needs the bearer token like every route except `/health` and the static `/dashboard` files.

## How to get to it (user POV)

- `GET /logs?lines=N` on the agent with `Authorization: Bearer $MLC_TOKEN`.
- `mlc-verify launch` sets `MLC_LOG_FILE` to the run's `bot.log`.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. The fake bot writes little, so append lines to
  `/tmp/mlc-verify/current/bot.log` first, e.g. 3000 `tick N` lines and `printf 'bad \xff\xfe\n'`.

- **Default.** `mlc-verify http /logs logs-default`: 200 lines ending with the last one written.
- **Count.** `mlc-verify http "/logs?lines=3" logs-lines`: exactly the last 3 lines; invalid bytes show
  as `�`.
- **Half line.** `printf 'half' >> bot.log`, then `mlc-verify http "/logs?lines=2" logs-partial`: the last
  line is `half` and `"partial": true`. `printf ' done\n' >> bot.log` and drive again: `half done`, no `partial`.
- **Bad count.** `curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $T" "127.0.0.1:$PORT/logs?lines=2001"`
  prints `422`.
- **Path ignored.** `?path=/etc/passwd&lines=2` returns the bot log tail, not that file.
- **Missing.** Move `bot.log` away; `/logs` returns 404 `log file not found`.

## Gotchas

- `mlc-verify http` raises on a non-2xx status, so drive the 404/422/401 cases with `curl`.
- Lines come back verbatim to any token holder, so the bot must never log secrets (tokens, vault values).
- The tail is cut at line boundaries; a single line longer than 4 MiB comes back as its last 4 MiB.
