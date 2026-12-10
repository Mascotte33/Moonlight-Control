# Agent Telegram alerts

The agent sends one Telegram message when the bot needs attention: a new `safety.tripped` entry, bot
state `error` or `stopped`, or agent status `stale`, `no_bot`, `invalid` or `unreadable`. It sends once per change, not
per snapshot, and holds a repeat of the same condition for 60 s. Alerts are off unless
`MLC_TELEGRAM_TOKEN` and `MLC_TELEGRAM_CHAT_ID` are both set.

## Sub-features

- `alerts-off` with either variable unset the agent runs normally and sends nothing.
- `alerts-safety` a new safety entry (e.g. `hp_critical`) sends `safety tripped hp_critical`.
- `alerts-bot-state` `estop` (bot `stopped`) sends `bot state stopped` once.
- `alerts-blind` a bot that stops publishing sends `agent status stale` once.
- `alerts-unreadable` a state read that hangs sends `agent status unreadable` once.
- `alerts-send-failure` an unreachable or slow Telegram logs `alert send failed: <type>` without the token; `/health` still answers.
- `alerts-no-redirect` a 3xx from the Telegram API is never followed: it logs `alert send failed: HTTPError: HTTP Error <code>`, no second request is made, and the token (plain or percent-encoded) is shown as `***`.

## How to get to it (user POV)

- Set `MLC_TELEGRAM_TOKEN` and `MLC_TELEGRAM_CHAT_ID` for `mlc-agent`; messages arrive in that chat.
- Agent log lines `alert sent: ...` and `alert send failed: ...`.

## Driving it with mlc-verify

Preconditions:

- No real Telegram: start a local capture server on 127.0.0.1 that answers `POST /bot<token>/sendMessage`
  with 200 and appends the JSON body to a file, then launch with
  `MLC_TELEGRAM_TOKEN=FAKE-test-token MLC_TELEGRAM_CHAT_ID=42 MLC_TELEGRAM_API=http://127.0.0.1:<port>`.

- **No alert while healthy.** `mlc-verify launch hunt`, `mlc-verify http /health alerts-before`. Nothing captured.
- **Bot state.** `mlc-verify cmd estop alerts-estop`, then `mlc-verify http /state alerts-after-estop`
  twice. Exactly one `bot state stopped` body captured.
- **Blind.** `kill -STOP` the `pids.bot` pid in `/tmp/mlc-verify/current/run.json`, wait 7 s,
  `mlc-verify http /health alerts-stale` (`stale`). One `agent status stale` body; `kill -CONT` after.
- **Unreadable.** `kill -STOP -<pgid>` the process group of `pids.bot` (the pid is the `uv` wrapper; the bot
  is its child), then `rm` the run directory's `state.json` and `mkfifo` it. Within about 3 s
  `mlc-verify http /health alerts-unreadable` shows `unreadable` and one `agent status unreadable` body is
  captured; `kill -CONT -<pgid>` after.
- **Safety.** `mlc-verify launch low_hp`; wait for one `safety tripped hp_critical` body;
  `mlc-verify http /state alerts-safety` shows `hp_critical` in `safety.tripped`.
- **Send failure.** Stop the capture server, `mlc-verify cmd estop alerts-estop-tg-down`,
  `mlc-verify http /health alerts-health-tg-down` still answers; the agent log has
  `alert send failed: URLError` and `grep -c <token>` on the log is 0.

- **Redirect refused.** Run a second local server that answers every `POST` with `302`, reason
  `Moved <percent-encoded token>` and `Location: http://127.0.0.1:<target>/bot<token>/sendMessage`, and a target
  server that logs every request. Launch with `MLC_TELEGRAM_TOKEN='FAKE-test:tok/en+x'` and
  `MLC_TELEGRAM_API` set to the redirector, `mlc-verify cmd estop alerts-redirect-estop`,
  `mlc-verify http /health alerts-redirect-health` (`ok`). The agent log has
  `alert send failed: HTTPError: HTTP Error 302: Moved ***`; the redirector got 1 request, the target 0, and
  `grep -c` of `tok/en` and `tok%2Fen` on the log are both 0.

## Gotchas

- `MLC_TELEGRAM_API` only exists to point at a local capture server; a non-http(s) value stops the agent at start.
- The agent polls the state file every 1 s, so an alert can lag the change by up to 1 s plus the send time.
- Safety entries seen before a `no_bot`, `invalid` or `unreadable` spell are kept, so the bot coming back with the same entry does not alert again.
- Redaction covers the token as is and any percent-encoding of its characters (either hex case, `+` for space); a server that echoes only part of the token is not redacted.
- A full send queue (20) drops the new alert and logs `alert dropped`.
