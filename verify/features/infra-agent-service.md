# Agent service role

The `agent_service` Ansible role runs `mlc-agent` on each laptop from a pinned commit of this repo. Each
sha gets its own root-owned checkout under `/home/<bot user>/mlc-releases/<sha>` with `uv sync --frozen`
run there. The `current` link switches with one rename, and the systemd user unit `mlc-agent.service`
restarts on failure. The agent binds only to the Tailscale IP or 127.0.0.1. Rolling back to the previous
sha is one playbook run.

## Sub-features

- `agent-service-release`: `-e agent_ref=<sha>` (full 40-hex sha only; a branch, short sha or upper case
  is refused) clones `agent_service_repo` at that sha into `mlc-releases/<sha>`. It then runs
  `uv sync --frozen --no-dev --python /usr/bin/python3` there with uv `agent_service_uv_version`,
  downloaded from GitHub and checked against `agent_service_uv_sha256`.
- `agent-service-switch`: `current` (and `previous`, the sha it replaced) is staged as `<link>.next` and
  moved over with `mv -T`, so it is never missing. Any switch restarts the agent.
- `agent-service-rollback`: `-e agent_rollback=true` swaps `current` and `previous` and restarts the agent.
  A second rollback goes forward again. With no installed `previous` the run stops before any change.
- `agent-service-unit`: `/etc/systemd/user/mlc-agent.service` (root, 0644) runs
  `mlc-releases/current/.venv/bin/mlc-agent` with `Restart=on-failure`. It is enabled through
  `~/.config/systemd/user/default.target.wants`, and the bot user lingers so the agent starts at boot.
- `agent-service-bind`: `agent_service_bind` is `tailscale` (default: the address from
  `tailscale ip -4`) or `127.0.0.1`. Anything else, an empty or `0.0.0.0` value, or a `tailscale ip -4`
  answer outside 100.64.0.0/10 stops the run before any change.
- `agent-service-token`: `MLC_BIND`, `MLC_PORT` and `MLC_TOKEN` (from `vault_mlc_agent_token`) live
  only in `/etc/moonlight-control/mlc-agent.env`, owned by the bot user with mode 0600. The unit names
  the file and never holds the token. A token the agent would refuse stops the run, and the token never
  shows in the output.
- `agent-service-idempotent`: a second run with the same sha reports `changed=0` and keeps the agent's PID.
  The run ends by waiting for the agent to listen on its bind address.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> agent_service.yml
  -e agent_ref=$(git rev-parse origin/main) --ask-vault-pass`. Roll back with
  `-e agent_rollback=true` instead of `agent_ref`. Run `tailscale.yml` first; it is not imported by
  `site.yml` because it needs a sha.
- If the repo is private, set `agent_service_repo` to a URL the laptop can clone (deploy key or token
  from Vault).
- On the laptop, as the bot user: `systemctl --user status mlc-agent`, `journalctl --user -u mlc-agent`,
  `readlink ~/mlc-releases/current`.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers. The container reaches the Ubuntu archive, GitHub (uv) and PyPI.
- The checkout has `HEAD` committed: the check pushes `HEAD` to a bare repo, and that sha is what it
  installs.

- **Full walk.** Run `verify/scripts/mlc-verify agent-service <name>`. It starts the systemd
  `arduino-udev-image`, a `bot` user and a fake `tailscale` that prints `100.100.7.7` (added to `lo`).
  It pushes `HEAD` plus one child commit (same tree) to a bare repo in the container. Then it plays
  `agent_service.yml` through the refusals (`0.0.0.0`, empty bind, empty and `0.0.0.0` Tailscale
  answers, a branch ref, a short token, a rollback with nothing installed), the install, a rerun, an
  upgrade to the child sha, a rollback, and `kill -9` of the agent. Evidence goes to
  `.verify-evidence/ansible-<ts>/<name>/`: `report.json` (recaps, link targets, unit states, `/health` on
  the Tailscale IP and on 127.0.0.1, the agent's cwd, env file mode) and `summary.txt`. All 18 checks (`any-address` is 0.0.0.0)
  must `PASS`.
- **Guards alone.** `uv run pytest -q infra/ansible/tests/test_agent_service_role.py` runs the bind,
  ref and token tasks with a fake `tailscale` (no Docker) and checks the role files.

## Gotchas

- The check needs network inside the container (apt, uv, PyPI), unlike the Tailscale lab; on a runner
  without outbound IPv4 it fails at the first install, not at a check.
- Releases are root-owned, so the agent cannot rewrite its own code; Python skips writing `__pycache__`.
- `uv sync` runs only when `.venv/bin/mlc-agent` is missing in that release, so a broken release
  directory must be deleted by hand before rerunning the same sha.
- A new sha whose agent does not listen within `agent_service_start_timeout` (60 s) fails the run after
  the switch; run `-e agent_rollback=true` to go back.
