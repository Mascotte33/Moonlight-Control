# Phone app

`mlc-hub` serves an installable web app at `/app/`: the fleet, one worker with its state, screenshot and
logs, E-STOP, stop and pause, and "Stop all". Every action goes phone, hub, agent, bot command socket; the app
never sends game input and has no `live_mode` switch and no resume.

## Sub-features

- `phone-install` has a manifest, icons and a service worker, so Android offers "Add to Home screen".
  The service worker caches only the app files, never state, logs, screenshots or the token. Each page load
  uses one version of all of them: the hub's when every file arrives within 3 s, else the last complete
  cached one, and the new version comes with the next page load.
- `phone-token` asks for the hub token once and keeps it on the phone; a wrong one shows an error and is not
  kept; "Forget token" removes it, also from other open tabs. A refusal (401) of an old token never removes a newer
  one saved in another tab: the page asks again with the saved token, and E-STOP and "Stop all" use it too.
  A page that comes back to the screen loads the saved token at once, before its next poll.
- `phone-fleet` is the "Workers" screen in look A: one card per worker with the game picture, the state tag on
  the picture, the name, how old the state is and `live_mode` in words. A stale or unreachable one is never
  shown as running. A tap on a card opens that worker. "Forget token" is below the last card.
- `phone-fleet-picture`: each card on screen asks the hub for its picture, at most every 15 s per worker and
  three at a time, only while the app is visible and never for an unreachable worker. A card with no picture, a
  failed one or a slow first one says "No picture"; the state is not delayed. The picture is grey and dark once
  the worker is stale, unreachable or not running, until a new one arrives.
- `phone-menu` floats at the bottom of the Workers screen: "Workers" and the alerts on/off button, with the
  alerts status just above.
- `phone-stop-all`: a round red "Stop all" button beside that menu. One tap, with no question, sends `estop` to
  every configured worker in parallel, also stale and unreachable ones; each bot releases all inputs (firmware `X`).
  A panel above the menu lists each worker as waiting, stopped, or FAILED with the reason. "Retry failed" sends
  only to the failed ones. "All stopped" appears only when every worker confirmed. When a later fleet answer shows
  a stopped worker starting or running again, or lists a worker that was sent no stop, the panel turns red, says
  "NOT ALL STOPPED" and names it until the next "Stop all" tap; a state from before the stop changes nothing,
  failed and waiting results stay, and nothing is sent without a tap. Known limit: the age of a state mixes the
  worker's clock with the hub's, so a worker clock that is S seconds behind hides "running again" for about S
  seconds after the stop; its card shows the state as that much older, or STALE. A tap before the list has
  loaded says "not sent yet" and is sent once the list arrives; if the hub does not answer it says FAILED and is
  still sent when the hub answers, while the page stays open. When the token is refused or forgotten, the token
  screen says what was not sent or not confirmed, and names workers running again or sent no stop.
  An unfinished "Stop all" is kept on the phone (`localStorage`, written after the requests are started): after a
  reload, or after opening a worker and coming back, the panel is red again, says when it was tapped, names each worker
  with no answer as "NOT CONFIRMED" and offers "Retry failed"; an early tap that was lost says "it was not sent".
  Coming back to a page the browser kept shows the newest record too, but an early tap that still waits is kept and sent,
  and results the phone could not store stay on the panel. Nothing is sent again without a tap. "All stopped" is not shown again after a reload. If the script did not load, the button is off and the panel says so.
- `phone-worker` shows one worker in look A: back and refresh-screenshot buttons, the game picture, the name,
  the state as the largest text, `live_mode` in words, then the log lines. It fits 375x812 without sideways
  scroll and says so at once when the hub does not answer. While the worker is stale or unreachable the
  picture is grey and dark.
- `phone-bar` floats at the bottom of the worker screen, clear of the phone's safe area: Pause and Stop in a
  pill, a round red E-STOP beside it. Results and Retry buttons show just above them. E-STOP stays
  in the same place at every scroll position, and the last log line scrolls clear of the bar, whose space follows
  its full size with the safe area. The keyboard focus ring is light on every button, E-STOP and Retry too.
- `phone-estop` sends E-STOP with one tap, also while the card is stale; all inputs are released
  (firmware `X`). With the hub gone it says failed and offers a retry. A tap while the page still loads
  says "not sent yet" and is sent once, as soon as it can be. The bar says "Ready" only when both `estop.js`
  and `relay.js` have loaded and run; if either fails while `estop_guard.js` loads, with or without `early_estop.js`, it says the app or the page
  "did not load, nothing was sent" without a tap. If only `early_estop.js` fails, the bar still becomes "Ready",
  and a tap before that shows "E-STOP FAILED: not sent yet" just above the floating bar and asks to keep the
  page open, because `estop.js` sends it once when it runs. It asks to reload at once when `estop.js` did not run, and if
  the message stays for 10 seconds. When no script loads at all (the hub died after the page was sent, without
  the service worker), the bar stays "Loading", nothing is sent, and that second advice is the way out.
  When `early_estop.js` runs and `estop.js`, `relay.js` or `token.js` cannot load, the page asks for it again 1 s
  after each failure, with no reload. A tap made meanwhile says "nothing was sent" and is sent once when E-STOP
  works. `worker.html` names `early_estop.js` twice, so losing it once is repaired; if both requests for it fail,
  a lost script needs a reload, and so does one that loaded but did not run. After a lost `relay.js` only the bar
  recovers: the card stays STALE until a reload. A lost `token.js` does not stop the card: a tab that
  already has the token keeps showing the worker, and one without it says "the app is still loading its token",
  asks the hub again every second and recovers too. After 10 such refusals in a row it says "the app could not load
  its token, reload the page" and asks every 2 s; the saved token is kept and the card still recovers if the script
  comes back. Test: `tests/e2e/test_phone_token_script_lost.py`.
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
  no sideways scroll on the worker screen or the list; Stop all sent once per worker, `worker-a` stopped with `X`,
  dead `worker-b` failed by name with a retry, and still
  named after a reload with nothing sent again;
  `live_mode` false. It saves JSON and five PNGs (fleet, worker running, worker after E-STOP, Stop all, Stop all reloaded) and stops its hub; `mlc-verify cleanup` after.
- **Workers cards: pictures, limits, dimming, released object URLs, 0, 1, 2 and 20 workers.** The pytest run
  below; the run directory has no X display, so `mlc-verify phone` shows "No picture" on its cards.
- **Look A: every state in words, contrast, touch targets, dimmed picture, safe area, last log line.**
  `uv run pytest -q tests/e2e/test_phone_worker_look_a.py`.
- **Stop all: two bots, one worker down, eight hanging, early tap, refused token, retry, a worker running again or newly listed, a reload, a late reply, the focus ring and the bar space.**
  `uv run pytest -q tests/e2e/test_phone_stop_all.py`.
- **HTTPS, stop, pause, stale, hub gone, early E-STOP tap, each E-STOP script missing.** `uv run pytest -q tests/e2e/test_phone_app.py`.

- **E-STOP and Stop all right after the page returns with an old token.** `uv run pytest -q tests/e2e/test_phone_token_return.py`.
- **One app version per page load, with a slow or failing file and an update.**
  `uv run pytest -q tests/e2e/test_phone_sw_snapshot.py`.
- **E-STOP comes back after a dropped script, taps sent once.** `uv run pytest -q tests/e2e/test_estop_script_recovery.py`.
- **The bar and the warning when `estop.js` never runs.** `uv run pytest -q tests/e2e/test_phone_estop_guard.py`.

## Gotchas

- E-STOP leaves the bot stopped; launch again before a second run.
- The app files need no token and hold no secrets; every `/api/` path needs the hub token.
- Playwright's `page.route` never sees `sw.js` or a script the service worker fetches. A test that holds
  or aborts an app script must open the page with service workers blocked (`WITHOUT_SW` in the e2e tests).
- "Forget token" moves down when the cards load, so a tap at that moment can open a worker instead. A test waits for
  the cards before it taps the button.
- Without an X display the agent answers the screenshot with 503; the worker screen's picture frame then shows
  that error and the card says "No picture".
