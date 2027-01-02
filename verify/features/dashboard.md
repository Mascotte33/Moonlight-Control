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
  refused it." and is not stored. A saved token stays (see `dashboard-reconnect`).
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
  A page loaded with a saved token while the agent does not answer (network down, error answer) keeps the token,
  says "Agent does not answer. Trying again with the saved token." and retries the same way, so E-STOP still has
  its token when the network is back. The login form is shown meanwhile ("Forget token" is not). A login from it
  that fails (agent unreachable, error answer, or a 401 for another token) names the reason, keeps the saved token
  and goes on trying with it. In that state only a 401 for the saved token itself clears it; a login that succeeds
  replaces it. Test: `tests/e2e/test_dashboard_login_while_retrying.py`.
- `dashboard-estop`: a red E-STOP button in a bar fixed to the top of every page state (before
  login, logged in, after "Forget token") and every screen size. One click, no confirm dialog, sends
  `POST /command {"cmd":"estop"}` with the token. It does not use the WebSocket or the shown state, so
  it works when the stream is down or stale. The bar shows the outcome: amber "E-STOP sent" while
  waiting, green "E-STOP confirmed" on 200 with `ok: true`, red "E-STOP FAILED" for 504 (bot did not
  answer), 502 (bad reply), 401 (no token), other statuses, agent unreachable, or no answer within
  5 s, and red "E-STOP REFUSED" for 200 with `ok: false`. Every red state shows "Retry E-STOP", which
  stays offered until an E-STOP is confirmed. Only the newest click's answer is shown.
  Test: `tests/e2e/test_dashboard_estop.py::test_a_late_failure_does_not_hide_a_newer_confirmation`.
- `dashboard-estop-loading`: the bar says "Loading" until `estop.js` has run, then "Ready". A tap while
  it loads says "not sent yet" and is sent once when `estop.js` runs (`dashboard/early_estop.js`, also
  used by the phone app). If
  `estop.js` cannot load, or loads but stops before its click handler is attached (syntax error, exception,
  empty file), the bar says "E-STOP FAILED: the page did not load, nothing was sent", never "Ready".
  If `estop.js` cannot load (a network change, an error answer), the page asks for it again 1 s after each
  failure, with no reload. A tap made meanwhile stays "nothing was sent" and is sent once when the script runs. A
  script that loaded but did not run is not run again (it could send twice); that needs a reload. `index.html`
  names `early_estop.js` twice, so losing it once is repaired; if both requests for it fail and `estop.js` is lost
  too, no script is left to recover the page and only a reload helps.
  Tests: `tests/e2e/test_early_estop.py` (loads but does not run),
  `tests/e2e/test_estop_script_recovery.py` (dropped script, recovery, one send),
  `tests/e2e/test_dashboard_estop.py::test_an_early_tap_is_kept_and_sent_once` and
  `::test_the_bar_says_failed_when_the_estop_script_cannot_load`.
- `dashboard-controls`: Pause, Resume and Stop buttons on the board send `POST /command` with
  `{"cmd":"pause"|"resume"|"stop"}` and the token, through the same code as E-STOP
  (`dashboard/command.js`), and show the outcome the same way in their own bar (`#control-bar`): amber
  "<CMD> sent", green "<CMD> confirmed", red "<CMD> FAILED" (504, 502, 401, other, unreachable, 5 s
  timeout) or "<CMD> REFUSED", with "Retry <CMD>" on every red state. Only the newest click's answer
  is shown. Stop and pause make the bot release all inputs (firmware `X`). The E-STOP bar is separate
  and unaffected. There is no `live_mode` control.
- `dashboard-screenshot`: "Refresh screenshot" fetches `/screenshot` on demand only (never on a
  timer). The reply must be `image/png` and at most 8 MiB (checked on `Content-Length` and while
  streaming); it is shown from a `blob:` URL (CSP `img-src 'self' blob:`), scaled to the panel width
  and at most 70% of the viewport height. Any failure (401, the agent's 503 with its reason, 502, 504,
  not a PNG, too large, 15 s timeout) is shown in red and hides the old image.
- `dashboard-logs`: "Refresh logs" fetches `/logs?lines=200` on demand and shows the lines as plain
  text (`textContent`, never HTML) in a scrolling box, with "older lines cut" when the agent says
  `truncated`. Errors (401, 404 no file, 503 not configured, 502, 504, timeout, malformed reply) are
  shown in red and clear the old lines.
- `fake-bot-serial`: `mlc-fake-bot --serial <pty>` sends `X` to the firmware on every release (pause,
  stop, estop, tripped safety rule); a missing `OK` makes the reply `ok: false`. `mlc-fake-arduino
  --log <file>` appends `<line> -> <reply>` for each line it handles. `mlc-verify launch` wires both.
- `ws-subprotocol-auth`: browsers cannot set headers on a WebSocket, so `/ws/state` also accepts
  `Sec-WebSocket-Protocol: mlc.bearer, <token>`. The agent echoes only `mlc.bearer`, never the token.
  The `Authorization` header still works. Anything else is closed with 1008 (HTTP 403).

- `dashboard-smoke`: `python -m mlc.hil.dashboard_check <agent-url>` passes only if `/dashboard/` is
  served without a token, has the `#estop` button and every script and stylesheet it names answers
  with content. `mlc-verify doctor` and the nightly HIL run use it. It never sends a command.

## How to get to it (user POV)

- Open `http://<agent ip>:8787/dashboard/` in a browser, paste `MLC_TOKEN`, press Connect.
- Pause, Resume, Stop, "Refresh screenshot" and "Refresh logs" are on the board below the fields.
- Every API call the page makes (`/state`, `/ws/state`, `/command`, `/screenshot`, `/logs`) carries the token; the static files do not.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes. Chromium for Playwright is installed
  (`uv run playwright install chromium`).

- **Release check (all in one).** `mlc-verify dashboard-all dashboard-release` runs login, controls,
  E-STOP, panels and the freshness walk below and exits 1 on a wrong outcome (a stuck freshness step
  raises); the checks are in
  `dashboard-release.json`, one JSON and PNG set per part beside it. It replaces the agent process, so
  run it last before cleanup. The screenshot panel is recorded but not judged (it depends on X11).
- **Smoke.** `mlc-verify doctor` includes it; against any agent:
  `uv run python -m mlc.hil.dashboard_check http://127.0.0.1:8787` prints `PASS`.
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
- **E-STOP tapped while the page loads.** On a fresh launch, `mlc-verify estop-early dashboard-estop-early`:
  holds `estop.js` back, clicks E-STOP, then lets it load. `status_before` is `Loading`, then
  `E-STOP tapped, not sent yet...`; `posts_while_loading: 0`, then `outcome: confirmed`, one POST and
  `firmware_lines_after_click: ["X -> OK"]`. `<name>-loading.png` shows the amber bar.
- **E-STOP with the bot down.** Kill the bot pid from `run.json`, then
  `mlc-verify estop dashboard-estop-bot-down`: `outcome: failed`, status text starts
  `E-STOP FAILED (504 timeout)`, `retry_offered: true`, no firmware lines. The PNG shows the red bar.
- **Controls.** `mlc-verify controls dashboard-controls`: clicks Pause, Resume, Stop. Each step must
  show `outcome: confirmed`; `bot_state` `paused`, `running`, `stopped`; `firmware_lines_after_click`
  `["X -> OK"]` for pause and stop and `[]` for resume; `posts` exactly the three command bodies.
- **Panels.** `mlc-verify panels dashboard-panels`: without X11 the screenshot shows `failed` with the
  agent's 503 reason; the log panel shows `ok` and the last lines of the run's `bot.log` (the fake bot
  is quiet, so append a line to `bot.log` to see one). For a real capture run `Xvfb :97 &` and launch
  with `env -u WAYLAND_DISPLAY XDG_SESSION_TYPE=x11 DISPLAY=:97 mlc-verify launch`; then the screenshot
  step is `ok` with `image_visible: true`.
- **Header WS still works.** `mlc-verify ws /ws/state ws-header 3`: 3 messages, `without_token=403`.
- **Tests.** `uv run pytest -q tests/e2e tests/test_agent_dashboard.py tests/test_dashboard_freshness_function.py
  tests/test_fake_bot_serial.py
  tests/test_dashboard_check.py tests/test_dashboard_smoke_wiring.py`.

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
- Under WSLg the agent sees a Wayland session and `/screenshot` answers 503; use Xvfb as above.
- The e2e stack sets `MLC_LOG_FILE` to `<run>/bot.log`, which nothing writes; tests write the lines
  they expect.
- CI installs Playwright chromium before the suite in every job that runs `tests/`.
- Browser tests run Chromium without netlink (`tests/e2e/no_netlink.py`, wraps the Playwright driver), so an
  interface added or removed on the host cannot abort a page load with `net::ERR_NETWORK_CHANGED`.
  `mlc-verify` browsers run unfiltered; rerun a drive that reports that error.
  `tests/e2e/test_network_changes.py` scans every browser process for a netlink socket: a process that cannot be
  read fails the test, unless it has exited (gone, or state `Z` or `X`).
