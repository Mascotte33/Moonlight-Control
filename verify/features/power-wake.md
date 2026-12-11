# Wake-on-LAN power wake

A powered-off or suspended Moonlight laptop can be woken from the PC. The `wol` Ansible role turns on
magic-packet Wake-on-LAN (`ethtool -s <nic> wol g`) on the wired NIC and keeps it across reboots, and
`mlc-power wake <host>` sends the magic packet and waits for the agent's `/health` to answer.

## Sub-features

- `wol-role-enable`: on a wired NIC that lists `g` in `Supports Wake-on`, the role sets `wol g` now and
  enables `mlc-wol@<nic>.service`, a oneshot unit that sets it again at every boot. A second run reports
  `changed=0`.
- `wol-role-skip`: a NIC without `g`, or a machine with no wired NIC, is skipped with a
  `Wake-on-LAN skipped on <host>: ...` message; the run passes and installs no unit.
- `power-wake-awake`: `mlc-power wake <host>` sends 6 x `ff` plus the `wol_mac` 16 times as one UDP
  broadcast to port 9, then polls `http://<ansible_host>:8787/health` and exits 0 once it answers.
- `power-wake-timeout`: exit 1 when `/health` has not answered within `--timeout` seconds (default 180).
- `power-wake-no-mac`: exit 2 with `host '<host>' has no wol_mac ...` and no packet sent; an unknown
  host, a malformed `wol_mac`, an unquoted all-digit `wol_mac` (YAML reads it as a number) or an
  inventory that is not a YAML mapping of groups also exits 2. Broken sibling groups do not hide a
  good host.
- `power-wake-send-error`: exit 1 with `could not send to <broadcast>:<port>` when the packet cannot
  be sent.

## How to get to it (user POV)

- Machines: `site.yml` runs `wol.yml` last, or run it alone:
  `cd infra/ansible && uv run ansible-playbook -i <inventory> wol.yml`. The NIC is the first `ether`
  interface with a driver whose name does not start with `wl` or `ww`; set `wol_interface` per host
  to pick another.
- PC: put `wol_mac: aa:bb:cc:dd:ee:ff` (the wired NIC's MAC) in the host's inventory vars, then
  `uv run mlc-power wake <host> --inventory <inventory.yml>` (or set `MLC_INVENTORY`). Options:
  `--timeout`, `--broadcast` (default `255.255.255.255`), `--wol-port` (default 9), `--agent-port`
  (default 8787). Host and group `vars` are merged, host wins; `ansible_host` is the address polled.

## Driving it with mlc-verify

Preconditions:

- `power-wake`: a fresh `mlc-verify launch hunt`; doctor passes.
- `wol`: Docker can start privileged containers. No launch is needed.

- **Wake CLI.** Run `verify/scripts/mlc-verify power-wake power-wake`. It writes a one-host inventory
  pointing at 127.0.0.1, listens on a local UDP port standing in for port 9, and runs the real
  `mlc-power wake` three times: against this run's agent (exit 0, packet bytes checked), against a dead
  port with `--timeout 3` (exit 1 after at least 3 s) and without `wol_mac` (exit 2, no packet).
  Evidence: `.verify-evidence/<run_id>/power-wake.json` with argv, exit, output, seconds and packet hex.
- **Role.** Run `verify/scripts/mlc-verify wol wol-role`. It runs
  `infra/ansible/tests/check_wol_in_container.py`: auto-detect finds no wired NIC (skip), the real
  `ethtool` on the container's veth reports no WoL (skip), then `tests/wol_fake_ethtool.py` stands in for
  a NIC with `pumbg`: first run sets `g`, second run changes nothing, the unit is enabled, a container
  restart sets `g` again from the unit, and a NIC with `pumb` is skipped. Evidence:
  `.verify-evidence/ansible-<ts>/wol-role/report.json` and `summary.txt`.

## Gotchas

- WoL needs the laptop on AC power and on the wired NIC; most laptops cannot wake from WiFi.
  BIOS "Wake on LAN" must be on as well; the role cannot set it.
- Quote `wol_mac` in the inventory: `wol_mac: '10:20:30:40:50:60'`.
- The magic packet is a broadcast: it reaches only machines on the PC's LAN, not over Tailscale.
- The unit runs after `network-online.target` and NetworkManager. A NetworkManager profile that sets
  `802-3-ethernet.wake-on-lan` explicitly can change the mode again on link up; leave it at its
  default or set it to `magic`. Check on a real laptop with `ethtool <nic> | grep Wake-on` after a reboot.
- Ansible versions differ on backslashes inside Jinja strings, so the role's regexes use none
  (pinned by `test_role_regexes_carry_no_backslashes`).
