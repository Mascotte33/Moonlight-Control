# Phone alerts

Prometheus alerts reach the phone as Web Push notifications, also with the app closed: Alertmanager calls
`mlc-hub` on the same PC, and the hub sends one encrypted message per alert to every subscribed phone.

## Sub-features

- `push-subscribe`: "Turn on alerts" in the app asks for permission and subscribes this phone; "Turn off alerts" and
  "Forget token" unsubscribe it. At most 20 phones. The list survives a hub restart.
- `push-alert`: each firing and each resolved alert shows the worker and the alert name, for example
  `Firing: MlcNoBot`. A repeat of the same alert within an hour is not sent again.
- `push-source`: `POST /api/alertmanager` answers only 127.0.0.1 with the alert secret; the hub token does not work
  there, and a request forwarded by a proxy such as `tailscale serve` is refused.
- `push-retry`: when the push service is down the hub retries, and answers 503 if it still fails so that Alertmanager
  sends again. A phone the service reports as gone (404 or 410) is removed.
- `push-hang`: a push service that hangs never delays E-STOP or the hub's exit.

## How to get to it (user POV)

- On the control PC start `mlc-hub` (see [Fleet hub](./hub.md)) with three more files outside the repo:
  `MLC_HUB_VAPID_KEY_FILE` (P-256 private key, PEM), `MLC_HUB_ALERT_SECRET_FILE` (at least 32 ASCII chars, not the hub
  token) and `MLC_HUB_SUBSCRIPTIONS_FILE` (written by the hub). `MLC_HUB_VAPID_SUBJECT` is the contact address sent to
  the push service. Without these the push paths answer 404.
- On the phone open the [app](./phone-app.md), tap "Turn alerts on" and allow notifications.

## Driving it with mlc-verify

- **Subscribe, fire, resolve, retry, gone.** Run `mlc-verify phone-push phone-push`; no launch is needed. It starts
  `mlc-hub` and a fake push service, turns alerts on in the app at 375x812 and posts alerts as Alertmanager does. It
  saves JSON and a PNG and stops everything it started.
- **Notification text, denied permission, reload, forget token.** `uv run pytest -q tests/e2e/test_phone_alerts.py`.
- **From a real fault to the push.** [Fault simulation](./observability-fault-sim.md).

## Gotchas

- `MLC_HUB_PUSH_TEST_ORIGIN` lets the hub push to a fake service on `http://127.0.0.1:<port>`; never set it on the
  control PC.
- Headless Chromium has no push service, so the proof replaces the browser's subscription with the fake one.
- A new VAPID key makes every phone's subscription useless: turn alerts off and on again on each phone.
