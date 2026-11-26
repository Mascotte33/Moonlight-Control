# Machine Tailscale role

The `tailscale` Ansible role installs Tailscale from the pinned apt key, joins the tailnet with a tagged
key from Ansible Vault (so node key expiry stays off) and writes the agent's `MLC_BIND` to the Tailscale
IP. The key download, the apt repository and the package install each retry through a network outage
of about two minutes, so a laptop on bad Wi-Fi still converges.

## Sub-features

- `tailscale-install-retries`: the key download, apt repository and package install retry
  `tailscale_network_retries` times (default 12), `tailscale_network_retry_delay` seconds apart
  (default 10). Ansible prints `FAILED - RETRYING` for each failed try.
- `tailscale-tagged-join`: joins only with a tagged key; an untagged key or empty `tailscale_tags` stops
  the run, and the key is never printed.
- `tailscale-agent-bind`: `/etc/moonlight-control/agent.env` holds `MLC_BIND=<tailscale IPv4>`.
- `tailscale-idempotent`: a second run reports `changed=0`, with or without the vault key once joined.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> tailscale.yml
  --ask-vault-pass`. `site.yml` runs it after `base.yml` and `arduino_udev.yml`.
- To ride out a longer outage, raise `tailscale_network_retries` in the inventory group vars.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers and the lab can pull `headscale/headscale:0.26.1`.

- **Lab run.** `mlc-verify` has no tailscale target; the lab is the recipe. Run
  `cd infra/ansible && uv run pytest -q tests/test_tailscale_role.py`. It starts a headscale container
  and an Ubuntu 24.04 systemd laptop on a private Docker network and runs `tailscale.yml` against it.
- **Outage proof.** `test_first_install_rides_out_a_30_second_egress_outage` deletes the laptop's
  default route, puts it back after 30 s, and runs the role. A pass needs `FAILED - RETRYING` on the
  key download and an installed `tailscale` binary. Removing the retries makes it fail within seconds
  with `Network is unreachable`.
- **Under load.** Run `uv run python verify/scripts/mlc-verify ansible base` in parallel with the lab
  run 5 times in a row; all runs must pass.

## Gotchas

- The lab needs internet access to pkgs.tailscale.com; with no network at all the retries run out after
  about two minutes plus the per-try timeouts, and the run fails at the key download.
- The outage test must stay first in the module: it covers the first install, and later tests reuse
  the installed laptop.
- Never print the auth key; tests assert it is absent from the play output.
