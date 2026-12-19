# Alertmanager Telegram route

Alertmanager sends critical and warning alerts to one Telegram chat. `infra/observability/alertmanager.yml`
is a template: `scripts/observability/render-alertmanager.py` fills the chat id from `MLC_TELEGRAM_CHAT_ID`
and writes the real config outside the repo. The bot token is never in the repo, the template, the
rendered config or any output: Alertmanager reads it from `bot_token_file`.

## Sub-features

- `telegram-route`: alerts with `severity` `critical` or `warning` go to the `telegram` receiver; any
  other severity (for example `info`) goes to `drop` and sends nothing.
- `telegram-grouping`: grouped by `host`; group wait 30 s, group interval 5 m, repeat every 4 h.
- `telegram-resolved`: a resolved group sends one `RESOLVED` message.
- `telegram-message`: plain text (no parse mode), one line naming the status, host and each condition
  with its severity, for example `FIRING worker-1: BotDown (critical)` or
  `RESOLVED worker-1: BotDown (critical)`. When one condition of a host resolves while others still
  fire, the message has a `RESOLVED` line for the resolved ones, then a `FIRING` line for the rest.
- `telegram-silence`: an alert matched by an Alertmanager silence sends nothing.
- `telegram-render`: `MLC_TELEGRAM_CHAT_ID` must be a non-zero integer (group ids are negative).
  `MLC_TELEGRAM_BOT_TOKEN_FILE` (absolute, outside the repo) overrides the default
  `/etc/alertmanager/telegram_bot_token`; `MLC_TELEGRAM_API` (http or https) overrides
  `https://api.telegram.org`. A bad value, an `--out` inside the repo or a template with an inline
  `bot_token` exits 2 with a message naming the problem and writes nothing. The output is mode 0600.
- `telegram-token-scan`: `tests/test_observability_telegram.py` fails the build on any tracked file
  holding a string shaped like a Telegram bot token (8-10 digits, `:`, 35 token characters).

## How to get to it (user POV)

- On the observability host: put the token in `/etc/alertmanager/telegram_bot_token` (readable by
  Alertmanager only), then
  `MLC_TELEGRAM_CHAT_ID=<chat id> scripts/observability/render-alertmanager.py --out /etc/alertmanager/alertmanager.yml`.
- Check it with `amtool check-config /etc/alertmanager/alertmanager.yml`.
- Start Alertmanager with `--web.listen-address=127.0.0.1:9093` (or the Tailscale IP) and
  `--cluster.listen-address=`; without the empty cluster flag it listens on `0.0.0.0:9094`.
- The real Telegram send is checked by the machine issue, not here.

## Driving it with mlc-verify

- `uv run python verify/scripts/mlc-verify observability-telegram <name>` renders the config with a fake
  chat id into the evidence folder (`alertmanager.rendered.yml`) and runs
  `tests/test_observability_telegram.py` (`junit.xml`, `summary.txt`). Exit 0 only if both pass.
- The tests download Alertmanager 0.35.1 (sha256-pinned, cached in `~/.cache/mlc-alertmanager`), run
  `amtool check-config` on the rendered example (and expect the raw template to fail), and run
  Alertmanager on 127.0.0.1 with the cluster listener off against a fake Telegram endpoint on
  127.0.0.1. They post four alerts (critical, warning, silenced, info) on four hosts and expect exactly
  two `FIRING` messages, then resolve one and expect exactly one `RESOLVED` message, each sent to
  `/bot<token>/sendMessage` with the rendered chat id.

## Gotchas

- The live test shortens group wait and group interval to 1 s in its copy of the rendered config; the
  template's timings are pinned by a static test.
- `amtool check-config` rejects the unrendered template because `chat_id` must be an integer.
- `render-alertmanager.py` refuses an `--out` inside the repo, so render evidence to a temp dir first.
- Test tokens must not look like real ones (`424242:fake-...`), or the token scan fails the build.
