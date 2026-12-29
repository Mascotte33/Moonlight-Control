# Alertmanager to the phone hub

Alertmanager posts critical and warning alerts to `mlc-hub`, which pushes them to the phone
([Phone push](./phone-push.md)). This is the only alert channel. `infra/observability/alertmanager.yml` is a
template: `scripts/observability/render-alertmanager.py` fills the hub address from `MLC_HUB_URL` and writes the
real config outside the repo. The shared secret is never in the repo, the template, the rendered config or any
output: Alertmanager reads it from `credentials_file`.

## Sub-features

- `hub-route`: alerts with `severity` `critical` or `warning` go to the `phone` receiver, a webhook to
  `<hub url>/api/alertmanager`; any other severity (for example `info`) goes to `drop` and sends nothing.
- `hub-grouping`: grouped by `host`; group wait 30 s, group interval 5 m, repeat every 4 h.
- `hub-resolved`: a resolved group is sent once, with `status` `resolved`.
- `hub-silence`: an alert matched by an Alertmanager silence sends nothing.
- `hub-render`: `MLC_HUB_URL` must be an https URL, or http on `hub-relay` or `127.0.0.1`, without a user, `?` or `#`.
  `MLC_ALERTMANAGER_HUB_SECRET_FILE` (absolute, outside the repo) overrides the default
  `/run/secrets/hub_alert_secret`. A bad value, an `--out` inside the repo or a template with inline
  `credentials` exits 2 with a message naming the problem and writes nothing. The output is mode 0600.
- `hub-secret-log`: a hub that answers 400 or 503 or refuses the connection never puts the secret in Alertmanager's log.
- `hub-token-scan`: `tests/test_observability_hub_webhook.py` fails the build on any tracked file holding a
  string shaped like a chat bot token (8-10 digits, `:`, 35 token characters).

## How to get to it (user POV)

- On the observability host: put the hub's alert secret (the file `MLC_HUB_ALERT_SECRET_FILE` names) where
  Alertmanager can read it, then
  `MLC_HUB_URL=http://hub-relay:8788 scripts/observability/render-alertmanager.py --out ~/.config/mlc/alertmanager.yml`.
- `http://hub-relay:8788` is the hub's address inside the compose stack ([Observability stack](./observability-stack.md)).
- Check it with `amtool check-config ~/.config/mlc/alertmanager.yml`.
- Start Alertmanager with `--web.listen-address=127.0.0.1:9093` (or the Tailscale IP) and
  `--cluster.listen-address=`; without the empty cluster flag it listens on `0.0.0.0:9094`.
- The hub accepts alerts from 127.0.0.1 only. The push to a real phone is checked by #361, not here.

## Driving it with mlc-verify

- `uv run python verify/scripts/mlc-verify observability-hub-webhook <name>` renders the config into the
  evidence folder (`alertmanager.rendered.yml`) and runs `tests/test_observability_hub_webhook.py`
  (`junit.xml`, `summary.txt`). Exit 0 only if both pass.
- The tests download Alertmanager 0.35.1 (sha256-pinned, cached in `~/.cache/mlc-alertmanager`), run
  `amtool check-config` on the rendered example (and expect the raw template to fail), and run Alertmanager on
  127.0.0.1 with the cluster listener off against a fake hub on 127.0.0.1. They post critical, warning,
  silenced and info alerts and expect only the first two to arrive, then resolve one and expect one more post.

- `uv run python verify/scripts/mlc-verify hub-relay <name>` needs Docker and port 9093 free. It starts Alertmanager
  and `hub-relay` from the compose file under its own project name, a real `mlc-hub` on 127.0.0.1 behind a systemd
  socket, and a local push server as the phone. PASS lines: only Alertmanager is published, on 127.0.0.1;
  `MlcNoBot` firing and then resolved each reach the phone. It removes the containers afterwards.

## Gotchas

- The live test shortens group wait and group interval to 1 s in its copy of the rendered config; the
  template's timings are pinned by a static test.
- `render-alertmanager.py` refuses an `--out` inside the repo, so render evidence to a temp dir first.
