# Bot release role

The `bot_release` Ansible role installs a pinned Moonlight git ref on a laptop and points
`/home/<bot user>/Moonlight` at it, so a bot release is repeatable and can be undone. It stops the bot
through `moonlight-bot.service` before it switches, so the unit's `ExecStopPost` releases every input
(firmware `X`). It never starts the bot, never sets `live_mode`, and is not imported by `site.yml`.

## Sub-features

- `bot-release-guard`: an empty `bot_release_ref`, one that starts with `-`, holds `..`, whitespace or shell
  characters, or one that does not resolve to a commit fails before any change (bot still running, no `X`,
  no `moonlight-releases/`, no symlink). A real `~/Moonlight` directory (not a symlink) is refused the same
  way.
- `bot-release-install`: the ref (tag, branch or full sha) is resolved to a sha in a throwaway clone, then
  fetched into `~/moonlight-releases/<sha>` as the bot user and `uv sync --frozen` runs there. The release
  counts as built only when `.git/mlc-release-ok` exists, so a failed sync is rebuilt on the next run.
- `bot-release-switch`: when `~/Moonlight` points elsewhere, the role stops `moonlight-bot` (fails if it is
  still active), writes the old sha to `~/moonlight-releases/previous`, then `ln -sfn` to
  `~/.Moonlight.new` and `mv -T` over `~/Moonlight`. The bot is left stopped.
- `bot-release-prune`: keeps the 3 newest releases (`bot_release_keep`), never removing the current or the
  previous one.
- `bot-release-idempotent`: a second run with the same ref reports `changed=0` and does not stop the bot.
- `bot-release-rollback`: run again with `bot_release_ref=$(cat ~/moonlight-releases/previous)`.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> bot_release.yml -e
  bot_release_ref=<tag or sha>`. The bot user defaults to `base_autologin_user`, the repo to
  `https://github.com/Mascotte33/Moonlight.git` (`bot_release_repo`), uv to `~/.local/bin/uv`
  (`bot_release_uv`).
- Then on the machine, as the bot user: `systemctl --user start moonlight-bot`.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers; `uv` and `git` on the host (no launch run is needed).

- **Install, refuse, switch, prune, roll back.** Run `verify/scripts/mlc-verify bot-release <name>`. It
  builds a 4-commit bare repo (tags `v1`..`v4`, each with a `uv.lock`), builds the `arduino-udev-image`,
  installs `bot_service` with the fake sd_notify bot and firmware emulator, then runs `bot_release.yml`:
  refused refs (empty, `--upload-pack=...`, `nope`, 40 zeros, real directory), `v1` with the bot running,
  `v1` again, `v2` by full sha with the bot running, `v3`, `v4`, and a rollback to `previous` with the bot
  running. Evidence goes to `.verify-evidence/ansible-<ts>/<name>/`: `report.json` (shas, each run's rc,
  changed count and last task, link, releases, previous, bot state, serial lines, `X` and symlink
  timestamps) and `summary.txt` (one `PASS`/`FAIL` line per check). All checks must `PASS`.
- **Role shape and guard.** `uv run pytest -q infra/ansible/tests/test_bot_release_role.py` runs the guard
  task through `ansible-playbook` for good and bad refs and checks the task order (stop before switch).

## Gotchas

- Laptops that still have a real `~/Moonlight` clone must move it away once; the role refuses to replace a
  directory.
- `systemctl --user stop` returns after `ExecStopPost`, so `X` is written before the switch; rc 5 (unit not
  loaded) is accepted, so a laptop without `bot_service` still switches. A bot started by hand outside the
  unit is not stopped.
- The release is built in place (not renamed), because `.venv` holds absolute paths.
- An abbreviated sha passes the guard but git cannot fetch it by name, so it fails at resolve; use a tag or
  the full sha.
- A private repo needs credentials for the bot user's git; none are in this repo.
