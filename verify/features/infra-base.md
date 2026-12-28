# Machine base role

The `base` Ansible role keeps a Moonlight machine able to see the game: it logs the bot user straight
into the Cinnamon X11 session (mss cannot capture Wayland), never blanks or locks the screen, and never
sleeps, including with the lid closed. Running it twice changes nothing.

## Sub-features

- `base-x11-autologin`: LightDM autologs `base_autologin_user` into `cinnamon` (X11) with no delay;
  conflicting keys in `/etc/lightdm/lightdm.conf` are removed.
- `base-no-blanking`: Cinnamon idle, screensaver, lock, display sleep and dimming are off in a system
  dconf database and locked, and the X server blank and DPMS timers are 0.
- `base-no-lid-sleep`: logind ignores the lid and idle, the Cinnamon lid actions are `nothing`, and every
  sleep target is masked.
- `base-x11-capture-libs`: the X11 and XCB client libraries `mss` 10.2 opens with `find_library`
  (`X11`, `Xfixes`, `Xrandr`, `xcb`, `xcb-randr`, `xcb-render`, `xcb-shm`, `xcb-xfixes`) are installed
  from `base_x11_capture_libraries`, so the agent's `GET /screenshot` returns a PNG instead of 503.
- `base-idempotent`: a second run reports `changed=0`.
- `base-preflight`: the run fails before changing anything if the user is missing, is root, or the
  session is not an installed X11 session.

## How to get to it (user POV)

- From WSL on the PC: `cd infra/ansible && uv run ansible-playbook -i <inventory> base.yml`, with
  `base_autologin_user` defaulting to `mascotte` from the group vars file `base.yml` of the inventory group (override per host
  in the inventory; no `-e` needed). `laptops` is the inventory group for every worker machine (all
  playbooks target it), whatever its form factor.
- `base.yml` and `arduino_udev.yml` need no vault password: the encrypted `secrets/vault.yml` is loaded
  only by the tailscale role, and only when the node must join (`include_vars`, falling back to
  `secrets/empty.yml` when the vault file is absent).
- `site.yml` runs `base.yml`, then `arduino_udev.yml`, then `tailscale.yml`, then `github_runner.yml`, then `wol.yml`
  ([Wake-on-LAN](./power-wake.md)). The Leonardo udev rule
  and ModemManager masking come from `arduino_udev`, proven by the CI `ansible-role` job, not here.

## Driving it with mlc-verify

Preconditions:

- Docker can start privileged containers (CI runners can; no launch run is needed).

- **Converge, idempotence, verify.** Run `verify/scripts/mlc-verify ansible base`. It installs the
  collections from `requirements.yml` (pinned GitHub commits, not Ansible Galaxy), builds `tests/base.Dockerfile` (Ubuntu 24.04, the Mint 22 base,
  with systemd, LightDM and the Cinnamon schemas), runs `base.yml` twice and `tests/base-verify.yml`
  once. Evidence goes to `.verify-evidence/ansible-<ts>/base/`: `converge-1.log`, `converge-2.log`,
  `verify.log`, `summary.txt`. A pass needs `changed>0` in the first recap, `changed=0 failed=0` in the
  second, and `failed=0` in verify.
- What verify proves: `gsettings get` as the bot user returns the awake values and `gsettings writable`
  is `false` for each; `lightdm --show-config` shows autologin into `cinnamon` and no `wayland`;
  logind over D-Bus reports `ignore` for the lid and idle; every sleep target is `masked`;
  `ctypes.util.find_library` resolves every library in `base_x11_capture_libraries`.
- **GitHub runner install.** The same run then applies the `github_runner` role's `user.yml` and
  `install.yml` through `tests/github-runner-install.yml`, twice, and `tests/github-runner-verify.yml`
  once. Registration and the service are skipped (they need a live token). Evidence:
  `runner-converge-1.log`, `runner-converge-2.log`, `runner-verify.log`, and the `runner` lines in
  `summary.txt`. A pass needs the same changed/idempotent/failed checks as base and prints
  `PASS runner install, idempotence and jq`.
- What runner verify proves: `package_facts` shows every package in `github_runner_packages` installed (`jq` and
  `ca-certificates` included, so `pr-gate.sh` runs and the release download validates TLS), and the
  runner user gets `high` from the same `jq` label filter `pr-gate.sh` uses.

## Gotchas

- Nothing restarts LightDM: autologin and session changes apply at the next boot. Only logind is
  reloaded (`Type=notify-reload` in systemd 255, so sessions survive).
- The container image seeds `/etc/lightdm/lightdm.conf` with a wrong user and a Wayland session, so a
  green verify also proves the override removal.
- The container has no Cinnamon or X server; the Xorg snippet is checked as a file, not as a running X.
- The test image already pulls some X libraries in with Cinnamon; the unit test pins the list to the
  names in the installed `mss` source, so an `mss` upgrade that needs a new library fails CI.
- `/etc/dconf/profile/user` is owned by the role and overwritten.
