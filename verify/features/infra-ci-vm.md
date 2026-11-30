# CI VM role

The `ci_vm` Ansible role rebuilds the CI VM `mlc-ci` with one command: docker (container ports published
on 127.0.0.1 only), pwsh from the snap store, a pinned and checksummed uv, and three GitHub Actions
runners (`control-pc`, `control-pc-2`, `control-pc-3`, label `control`) as systemd units with
`Restart=always`. No runner token is stored: each one is fetched live with `gh` while a runner is not
registered.

## Sub-features

- `ci-vm-docker`: `docker.io`, `docker-buildx`, `git` and `snapd` from apt; `/etc/docker/daemon.json`
  is `{"ip": "127.0.0.1"}`, so `docker run -p` binds loopback, and no TCP API host is set.
- `ci-vm-pwsh`: `snap install powershell --classic`, skipped once `/snap/bin/pwsh` exists.
- `ci-vm-uv`: the pinned uv release, sha256-checked, in `/opt/uv-<version>`, linked as
  `/usr/local/bin/uv` and `uvx`.
- `ci-vm-runners`: the `github_runner` role once per runner, each with its own user (`<name>-runner`, in
  `docker`), directory `/opt/actions-runner-<name>` and unit `actions-runner-<name>`; handlers flush per
  runner so each one restarts with its own unit. The run refuses labels without `control` or with
  `moonlight` (laptop and HIL jobs never land on the VM).
- `ci-vm-idempotent`: a second run of the docker and uv tasks reports `changed=0`.

## How to get to it (user POV)

- From WSL on the PC, with `gh` logged in as a repo admin: `cd infra/ansible && uv run ansible-playbook
  -i <inventory> ci_vm.yml`, where the inventory puts `mlc-ci` in the group `ci`. `site.yml` does not run
  it (laptops only).
- Replacing the hand-built runners: stop and uninstall their old services first (`sudo ./svc.sh stop`
  and `sudo ./svc.sh uninstall` in each old runner directory); the role registers the same names with
  `--replace`.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers (CI runners can; no launch run is needed).

- **Converge, idempotence, verify.** `verify/scripts/mlc-verify ansible ci-vm` runs the full converge
  script; after the base and runner stages it applies `tests/ci-vm-install.yml` (the role's `docker.yml`
  and `uv.yml`) twice and `tests/ci-vm-verify.yml` once to the `ci` group of `tests/base-inventory.yml`.
  Evidence in `.verify-evidence/ansible-<ts>/ci-vm/`: `ci-vm-converge-1.log`, `ci-vm-converge-2.log`,
  `ci-vm-verify.log` and the `ci-vm` lines of `summary.txt`, ending with
  `PASS ci-vm docker on loopback, uv pinned, idempotent`.
- What verify proves: `daemon.json` has `ip` `127.0.0.1` and no `hosts`; `docker` is `active`; `ss`
  shows no docker or containerd socket on `0.0.0.0`, `[::]` or `*`; `uv --version` is the pinned one.
- pwsh, registration and the runner units are proven by `infra/ansible/tests/test_ci_vm_role.py`
  (snap task, rendered unit per runner with `Restart=always`, label guard, per-runner flush).

## Gotchas

- snapd does not run in the converge container, so pwsh is checked statically, not installed there.
- Registration needs a live token, so the converge never registers or starts a runner.
- Runner users are in `docker`, which is root-equivalent on the VM; only same-repo PRs reach these
  runners (`CI_RUNNER` is ignored for forks).
