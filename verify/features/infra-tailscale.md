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
- The host running the tests can reach pkgs.tailscale.com (the lab containers do not need to).

- **Lab run.** `mlc-verify` has no tailscale target; the lab is the recipe. Run
  `cd infra/ansible && uv run pytest -q tests/test_tailscale_role.py`. On a private Docker network it
  starts headscale, a repository mirror and an Ubuntu 24.04 systemd laptop, then runs `tailscale.yml`.
- **Mirror.** `tests/tailscale_mirror.py` downloads, on the host, the pinned key, the signed
  `InRelease`, the amd64 and all `Packages` indexes and the newest `tailscale` and
  `tailscale-archive-keyring` packages (sha256 checked against the index; packages cached in
  `~/.cache/mlc-tailscale-mirror`). A container serves them over HTTPS as `pkgs.tailscale.com` on its
  lab IP only, with a lab-only CA the laptop trusts. The files and the CA go into the containers with
  `docker cp`, not bind mounts, so they arrive even when the daemon cannot see the runner's paths. If
  the mirror does not answer within 60 s, setup fails with the laptop's probe error, the mirror
  container's state and exit code, and its log. The role's URLs, key checksum and apt signature
  check are unchanged.
- **Outage proof.** `test_first_install_rides_out_a_30_second_repository_outage` pauses the mirror,
  unpauses it after 30 s, and runs the role. A pass needs `FAILED - RETRYING` on the key download and
  an installed `tailscale` binary. Removing the retries makes it fail.
- **Under load.** Run `uv run python verify/scripts/mlc-verify ansible base` in parallel with the lab
  run 5 times in a row; all runs must pass.

## Gotchas

- Lab containers on some CI runners lose outbound IPv4 for over an hour, which no retry can cover, so
  no container fetches from the internet: the host fills the mirror, and the laptop image is built
  with `docker build --network host` (apt retries 10 times), so a new Dockerfile also builds there.
- The laptop image carries `iptables` (the package dependency) and has no Ubuntu sources, so apt in the
  lab sees only the mirror. The image tag is a hash of `laptop.Dockerfile`, so branches with
  different Dockerfiles do not overwrite each other's image.
- A cancelled or timed-out job never runs the lab's cleanup, so each lab start first removes lab
  containers and networks (`mlc-ts-*`, `mlc-headscale-*`, `mlc-laptop-*`, `mlc-ts-mirror-*` with an
  8-hex tag) older than 1 h, unpausing a mirror left paused. Younger labs may belong to a parallel job.
- A failed join prints the laptop's `tailscaled` journal and the headscale log, and the test's own
  `tailscale up` gives up after 120 s instead of hanging.
- The outage test must stay first in the module: it covers the first install, and later tests reuse
  the installed laptop.
- Never print the auth key; tests assert it is absent from the play output.
