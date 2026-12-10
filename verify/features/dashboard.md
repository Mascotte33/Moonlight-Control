# Dashboard

The agent serves a small browser dashboard at `/dashboard` on its existing bind (127.0.0.1 or the
Tailscale IP), so a user can see the bot status without curl. The page is static vanilla HTML and JS;
it only calls the agent API with the bearer token and never sends game input. `live_mode` is shown
read-only and is never changeable here.

## Sub-features

- `dashboard-static`: `GET`/`HEAD` on `/dashboard`, `/dashboard/` and files under it are public;
  any other method there is 401. Paths that only start with the word (`/dashboardx`) and `..` tricks
  are not public.
- `dashboard-token`: the token is typed into a password field, kept in `sessionStorage` (`mlc.token`)
  only, never in `localStorage`, cookies, the URL or the console. The field has no `name` and the CSP
  sets `form-action 'none'`, so a submit without JS cannot put it in a URL. "Forget token" clears it.
- `dashboard-wrong-token`: a token the agent refuses (401 on `/state`) shows "Wrong token: the agent
  refused it." and is not stored.
- `dashboard-stream`: after `/state` succeeds the page opens `/ws/state` and shows the bot status.
- `dashboard-state-view`: the board shows the agent status, bot state, uptime (`h:mm:ss`), `live_mode`
  and version from the WS stream (first frame from `/state`).
- `dashboard-freshness`: a banner shows `LIVE`, `STALE` or `DISCONNECTED`, a reason and the snapshot
  age; `#board[data-freshness]` carries the level. The pure function `freshness()` in
  `dashboard/staleness.js` decides it, re-run every 250 ms. Age is the larger of now minus the
  snapshot `ts` and now minus when the page first saw that `ts`, so a browser clock behind the worker
  cannot make old data look fresh. `STALE` (reason "no new state") when the agent says `stale` or the
  age is over 5 s (same as the agent's `STALE_AFTER_S`). `DISCONNECTED` with "bot down" when the agent
  says `no_bot`, `invalid`, `unreadable` or anything unknown, or the age is over 15 s (a killed bot
  leaves its state file); with "agent unreachable" when the WS is closed. Any level but `LIVE` greys
  out and strikes through the fields; with no snapshot they show `-`.
- `dashboard-reconnect`: when the WS closes the page retries every 1 s: `/state` first (401 forgets
  the token and shows "Wrong token"), then the WS. "Forget token" stops the retries.
- `dashboard-estop`: a red E-STOP button in a bar fixed to the top of every page state (before
  login, logged in, after "Forget token") and every screen size. One click, no confirm dialog, sends
  `POST /command {"cmd":"estop"}` with the token. It does not use the WebSocket or the shown state, so
  it works when the stream is down or stale. The bar shows the outcome: amber "E-STOP sent" while
  waiting, green "E-STOP confirmed" on 200 with `ok: true`, red "E-STOP FAILED" for 504 (bot did not
  answer), 502 (bad reply), 401 (no token), other statuses, agent unreachable, or no answer within
  5 s, and red "E-STOP REFUSED" for 200 with `ok: false`. Every red state shows "Retry E-STOP", which
  stays offered until an E-STOP is confirmed. Only the newest click's answer is shown.
- `fake-bot-serial`: `mlc-fake-bot --serial <pty>` sends `X` to the firmware on every release (pause,
  stop, estop, tripped safety rule); a missing `OK` makes the reply `ok: false`. `mlc-fake-arduino
  --log <file>` appends `<line> -> <reply>` for each line it handles. `mlc-verify launch` wires both.
- `ws-subprotocol-auth`: browsers cannot set headers on a WebSocket, so `/ws/state` also accepts
  `Sec-WebSocket-Protocol: mlc.bearer, <token>`. The agent echoes only `mlc.bearer`, never the token.
  The `Authorization` header still works. Anything else is closed with 1008 (HTTP 403).

## How to get to it (user POV)

- Open `http://<agent ip>:8787/dashboard/` in a browser, paste `MLC_TOKEN`, press Connect.
- Every API call the page makes (`/state`, `/ws/state`) carries the token; the static files do not.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. Chromium for Playwright is installed
  (`uv run playwright install chromium`).

- **Login.** `mlc-verify dashboard dashboard-login`: tries a random token first
  (`wrong_token_error` set, `<name>-wrong.png`), then the run token (`bot_status` is `ok`,
  `<name>.png`). The JSON must show `session_storage_has_token: true`, `local_storage_items: 0`,
  empty `cookies` and `false` for `token_in_urls`, `token_in_console` and `token_in_agent_log`.
- **Freshness walk.** `mlc-verify dashboard-freshness <name>`: on a fresh run it shows `LIVE`,
  SIGSTOPs the bot (`STALE`, "no new state", age >= 5 s), SIGCONTs it (`LIVE`), stops the agent
  (`DISCONNECTED`, "agent unreachable") and respawns it (`LIVE` again). One PNG per step plus
  `<name>.json`. Run it last before cleanup: it replaces the agent process.
- **E-STOP.** `mlc-verify estop dashboard-estop`: logs in, clicks E-STOP once. The JSON must show
  `outcome: confirmed`, `retry_offered: false`, one POST to `/command` with body `{"cmd":"estop"}`,
  no `dialogs`, and `firmware_lines_after_click: ["X -> OK"]`.
- **E-STOP with the bot down.** Kill the bot pid from `run.json`, then
  `mlc-verify estop dashboard-estop-bot-down`: `outcome: failed`, status text starts
  `E-STOP FAILED (504 timeout)`, `retry_offered: true`, no firmware lines. The PNG shows the red bar.
- **Header WS still works.** `mlc-verify ws /ws/state ws-header 3`: 3 messages, `without_token=403`.
- **Tests.** `uv run pytest -q tests/e2e tests/test_agent_dashboard.py tests/test_dashboard_freshness_function.py
  tests/test_fake_bot_serial.py`.

## Gotchas

- The agent only pushes when the payload changes, so a paused bot sends nothing after the `stale`
  frame; the 250 ms tick, not new messages, moves the age and the level.
- A killed bot leaves `state.json`, so it reads `STALE` for 15 s before `DISCONNECTED` ("bot down").

- The CSP forbids `eval`, so Playwright's string `wait_for_function` fails on this page; wait with
  `expect(locator)` instead.
- A token with characters outside the RFC 7230 token set (for example `,` or `/`) cannot travel as a
  WebSocket subprotocol and the browser refuses to open the stream; generate tokens with
  `openssl rand -hex 32` or `secrets.token_urlsafe`.
- `mlc-verify http /dashboard/` fails: that helper expects JSON. Use `mlc-verify dashboard`.
- The fake arduino's pty must be in raw mode with echo off on the bot side (`SerialLine` does it);
  otherwise the emulator reads its own `OK` back as a command.
- E-STOP before login has no token, so the agent answers 401 and the bar says so in red; it still
  never sends anything but `POST /command`.
- CI installs Playwright chromium before the suite in every job that runs `tests/`.
