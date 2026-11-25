# Plan (summary)

The full, living plan with the risk register is the shared doc "Moonlight Control — Project Plan".
This file is the copy agents read.

## Phases
| # | Phase | Done when |
| --- | --- | --- |
| 0 | Foundations: contract, fake bot, fake Arduino, CI, review agents | CI green; simulators cover all scenarios |
| 1 | Machine hardening (Ansible base role, Mint 22.3 Cinnamon, X11, LightDM autologin, no blanking/lid sleep, ModemManager off, udev, Tailscale, self-hosted runner, nightly HIL) | Fresh machine ready with one command; nightly HIL green |
| 2 | Moonlight integration PR: safety rules, systemd watchdog, release-all, telemetry snapshots, command socket, dead-man switch | Bot passes contract tests against this repo |
| 3 | Agent MVP: control, WS state, screenshot, logs, token auth, Tailscale bind, Telegram alerts | Works end to end against fake bot |
| 4 | Dashboard MVP with E-STOP and staleness | Playwright suite green |
| 5 | Full automation: releases, rollback, firmware flash, WoL or smart plug | One-command deploy and rollback |
| 6 | Observability in Docker on the PC (WSL2) | Alerts fire on simulated faults |
| 7 | Config, profiles, sessions | Hot reload works |
| 8 | k3s in WSL2 or a Hyper-V VM | Stack runs on k3s via Helm |
| 9 | Extras: map, perception debug, Tauri | — |

## Top risks (full register in the shared doc)
- X11 only: mss cannot capture Wayland. Pin the Cinnamon X11 session.
- Screen blanking/lock, lid sleep, no auto-login: bot goes blind. Phase 1 disables them.
- ModemManager grabs the Leonardo: udev ignore rule or remove it.
- Tailscale key expiry after ~180 days: disable for the machine.
- Network loss: the bot must stay safe on its own (local safety rules, dead-man switch).
- Local CI runner (billing fallback) runs PR code with secrets and passwordless sudo on a persistent WSL distro:
  same-repo PRs only (forks stay on GitHub-hosted), actions pinned to SHAs, distro isolated from the builders'.

## Environment
- Machine: Linux Mint 22.3 Cinnamon (Ubuntu 24.04 base), X11, LightDM.
- PC: Windows with WSL2 (Ansible, Docker, k3s run there).
- Alerts: Telegram bot.

## Review pipeline
Implementer (Claude) -> CI -> functional testing agent (Claude, tests only) -> independent reviewer
(Claude Sonnet 5.5 high, comments only) -> auto-merge for low-risk labels, human approval for `needs-human`.
