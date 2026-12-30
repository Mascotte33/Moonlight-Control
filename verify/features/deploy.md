# Canary-first deploy and rollback

`mlc-deploy` on the PC rolls a bot or agent release to the inventory's `canary` laptop first, checks
it through the agent, then rolls it to the other laptops one at a time. A host that fails its check is
rolled back and the rollout stops there. It only runs the `bot_release.yml` and `agent_service.yml`
playbooks, never sends game input and never sets `live_mode`.

## Sub-features

- `deploy-canary-first`: `mlc-deploy bot|agent <ref>` plays `bot_release.yml` (`bot_release_ref`) or
  `agent_service.yml` (`agent_ref`) with `--limit <host>`: the single host of group `canary` first, then
  every other host of `laptops` in inventory order. Other groups (the CI VM) are never touched.
- `deploy-check`: after each host it polls, up to `--check-timeout` (120 s), `GET /health` (200,
  `agent: ok`) and `GET /state` with `MLC_TOKEN` (`status: ok`, so the snapshot is fresh, or `no_bot` for an agent deploy
  when no bot is running, and `snapshot.bot.live_mode` false). A bot release leaves the bot stopped, so a bot deploy first starts
  `moonlight-bot` as the bot user with one ad-hoc `ansible` call.
- `deploy-stop-on-failure`: a failed playbook, bot start or check runs that host's rollback
  (`bot_release_rollback=true` / `agent_rollback=true`), stops and exits 1 with
  `mlc-deploy: <host> failed check <health|state|playbook|start-bot>: <reason>; rolled back; stopped`.
  If the rollback itself fails, the message ends `rollback exited N, so the new release stays installed`
  instead of `rolled back`. Hosts after it are not touched; hosts before it keep the new release.
- `deploy-rollback`: `mlc-deploy rollback bot|agent` rolls back every host, canary first, and exits 1
  naming the hosts whose rollback failed.
- `deploy-live-guard`: before anything runs, and again before each host, any host whose `/state`
  reports `live_mode` true stops the run (`refusing to deploy: <host> reports live_mode true`, exit 1).
  The same guard applies to `rollback`. A host that turns live after its check and before its playbook
  starts is not caught; the window is the time of one round of `/state` reads.
- `deploy-refusals`: exit 2 before any playbook when `MLC_TOKEN` is unset, `canary` does not hold
  exactly one host, the canary is not in `laptops`, or `agent_service_port` is not a port. A ref that is
  empty, starts with `-` or holds whitespace is refused by the parser, and an agent ref must be a full
  40-character lowercase sha (what the `agent_service` role accepts).
- `deploy-fresh-host`: a fresh canary works. CI job `fresh-host` runs
  `infra/ansible/tests/check_fresh_host_in_container.py` on three clean Ubuntu 24.04 containers and
  checks each fresh-host case: a first `bot_release` of a ref without `uv.lock` is refused before any
  change (no release, no `~/Moonlight`, no `X`); `--check` first installs of `bot_release` and
  `agent_service` pass and install nothing; a first bot install with the bot inactive (no previous
  release) links the release and leaves the bot stopped; a real `mlc-deploy agent <sha>` first install
  with no bot passes its check (`no_bot`); a `firmware_flash` with the bot inactive verifies and leaves
  it stopped, and its `--check` run touches nothing.

## How to get to it (user POV)

- From WSL on the PC, repo root: `MLC_TOKEN=<agent token> uv run mlc-deploy bot v1.4.0 --inventory
  infra/ansible/inventory.yml`, or `uv run mlc-deploy agent $(git rev-parse origin/main) --inventory ...`.
- Roll back: `uv run mlc-deploy rollback bot --inventory infra/ansible/inventory.yml`.
- The inventory needs a `canary` group with one laptop that is also in `laptops`. Each host is reached at
  `ansible_host` (or its name) on `agent_service_port` (8787), the same address the agent binds.
- The agent playbook needs the vault: set `ANSIBLE_VAULT_PASSWORD_FILE` (ansible reads it directly).
- `--playbook-dir` (default `infra/ansible`) is where the playbooks and `ansible.cfg` live.

## Driving it with mlc-verify

Preconditions:

- A fresh `mlc-verify launch hunt`; doctor passes.

- **Rollout walk.** Run `verify/scripts/mlc-verify deploy <name>`. It writes 4-laptop inventories
  (`laptop2` is the canary) pointing at this run's agent, puts stub `ansible-playbook` and `ansible`
  first on `PATH` (they log their argv and exit 0) and runs the installed `mlc-deploy`: a bot deploy on
  every host, a bot deploy with the canary on a dead port, an agent deploy with `laptop3` on a dead port
  (`--check-timeout 2`) and `rollback agent`. Evidence `.verify-evidence/<run>/<name>.json` holds each
  case's argv, exit code, output, the ordered playbook steps and `/state` after. All 5 checks must
  `PASS`.
- **Fresh host.** `uv run python infra/ansible/tests/check_fresh_host_in_container.py` (needs
  Docker, about 30 s warm). It prints one `PASS`/`FAIL` line per fresh-host case on stderr and the
  evidence JSON on stdout; all 11 must `PASS`. It runs `mlc-deploy` from a venv built in the container
  from the committed `HEAD`, so commit before you run it.
- **live_mode guard and refusals.** `uv run pytest -q tests/test_deploy_cli.py` runs the same with a
  real fake bot and agents, plus an agent whose state file reports `live_mode` true (no playbook runs),
  live mode turned on mid-rollout, a failing playbook and the bad inventories. The live snapshot is
  dated now, just before the check: one older than 5 s reads as `stale`, and one dated ahead is not a real bot's.

## Gotchas

- Run the installed script (`.venv/bin/mlc-deploy`) to use stubs: `uv run` puts the venv's real
  `ansible-playbook` ahead of them on `PATH`.
- A host whose `/state` cannot be read is not counted as live; it is printed and its own check fails
  after the playbook.
- Rollback is a swap of `current` and `previous`. A bot playbook that fails before its switch (a ref
  that does not resolve, a lost `git fetch`) is still rolled back, which moves that host one release
  back; redeploy the release it had.
- Rollback after a failed bot check leaves the bot stopped (its unit sent `X`); start it by hand once
  the release is fixed.
- `rollback` does not check the hosts afterwards; agent rollback restarts the agent, bot rollback leaves
  the bot stopped.
