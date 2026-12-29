# Phone app

`mlc-hub` serves an installable web app at `/app/`: the fleet, one worker with its state, screenshot and
logs, and E-STOP, stop and pause. Every action goes phone, hub, agent, bot command socket; the app
never sends game input and has no `live_mode` switch and no resume.

## Sub-features

- `phone-install` has a manifest, icons and a service worker, so Android offers "Add to Home screen".
  The service worker caches only the app files, never state, logs, screenshots or the token.
- `phone-token` asks for the hub token once and keeps it on the phone; a wrong one shows an error and is not
  kept; "Forget token" removes it, also from other open tabs.
- `phone-fleet` shows a card per worker; a stale or unreachable one is never shown as running.
- `phone-worker` shows state, screenshot and logs of one worker and fits 375x812 without sideways scroll.
  It says so at once when the hub does not answer.
- `phone-estop` sends E-STOP with one tap, also while the card is stale; all inputs are released
  (firmware `X`). With the hub gone it says failed and offers a retry. A tap while the page still loads
  says "not sent yet" and is sent once, as soon as it can be. The bar says "Ready" only when both `estop.js`
  and `relay.js` have loaded; if either fails it says the app or the page "did not load, nothing was sent". If
  `early_estop.js` fails, the bar still becomes "Ready", and a tap before that shows "E-STOP FAILED: not
  sent" at the bottom of the page until `estop.js` runs and sends it once.
- `phone-stop-pause` stops or pauses the bot; both release all inputs.

## How to get to it (user POV)

- On the control PC: start `mlc-hub` (see [Fleet hub](./hub.md)) and open `http://127.0.0.1:8788/app/`.
- On the phone: open the HTTPS address given by `tailscale serve` with `/app/` at the end, enter the
  hub token, then "Add to Home screen". Installing needs HTTPS; plain http works only on localhost.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes; Chromium for Playwright is installed.

- **Token, fleet, install, E-STOP.** Run `mlc-verify phone phone-app`. It starts `mlc-hub` over the run's
  agent (`worker-a`) and a dead address (`worker-b`) and opens the app at 375x812. PASS lines: wrong token
  refused; worker-a running and worker-b not; installable; E-STOP confirmed and `X` in `firmware.log`;
  `live_mode` false. It saves JSON and two PNGs and stops its hub; `mlc-verify cleanup` after.
- **HTTPS, stop, pause, stale, hub gone, early E-STOP tap, each E-STOP script missing.** `uv run pytest -q tests/e2e/test_phone_app.py`.

## Gotchas

- E-STOP leaves the bot stopped; launch again before a second run.
- The app files need no token and hold no secrets; every `/api/` path needs the hub token.
- Playwright's `page.route` never sees `sw.js` or a script the service worker fetches. A test that holds
  or aborts an app script must open the page with service workers blocked (`WITHOUT_SW` in the e2e tests).
