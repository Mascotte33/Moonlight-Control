# Dashboard

The agent serves a small browser dashboard at `/dashboard` on its existing bind (127.0.0.1 or the
Tailscale IP), so a user can see the bot status without curl. The page is static vanilla HTML and JS;
it only calls the agent API with the bearer token and never sends game input. `live_mode` is not shown
or changeable here.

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
- **Header WS still works.** `mlc-verify ws /ws/state ws-header 3`: 3 messages, `without_token=403`.
- **Tests.** `uv run pytest -q tests/e2e tests/test_agent_dashboard.py`.

## Gotchas

- The CSP forbids `eval`, so Playwright's string `wait_for_function` fails on this page; wait with
  `expect(locator)` instead.
- A token with characters outside the RFC 7230 token set (for example `,` or `/`) cannot travel as a
  WebSocket subprotocol and the browser refuses to open the stream; generate tokens with
  `openssl rand -hex 32` or `secrets.token_urlsafe`.
- `mlc-verify http /dashboard/` fails: that helper expects JSON. Use `mlc-verify dashboard`.
- CI installs Playwright chromium before the suite in every job that runs `tests/`.
