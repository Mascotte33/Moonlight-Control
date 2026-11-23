# Moonlight Control

Monitor, control and fully automate the [Moonlight](https://github.com/Mascotte33/Moonlight) bot
running on a Linux machine, from a Windows PC, over Tailscale.

Status: **phase 0 (foundations)**. See [docs/plan.md](docs/plan.md).

## Quick start (no game, no hardware)

```bash
uv sync
uv run pytest -q                       # contract, simulators, agent, ZeroMQ end-to-end
uv run mlc-fake-bot --scenario hunt &  # publishes state over ZeroMQ + state.json
uv run mlc-agent &                     # http://127.0.0.1:8787/health and /state
```

## What is here
| Path | What |
| --- | --- |
| `contract/` | Versioned JSON Schemas shared with the Moonlight bot |
| `src/mlc/sim/fake_bot.py` | Fake bot with scenarios: hunt, low_hp, stuck, black_frame, arduino_lost |
| `src/mlc/sim/fake_arduino.py` | Emulator of the Leonardo firmware protocol, watchdog and kill switch |
| `src/mlc/agent/` | Machine agent (skeleton; full API in phase 3) |
| `.github/workflows/` | CI, functional testing agent, independent review (Claude Sonnet 5.5, high effort) |

## Required repository secret
`CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`, uses your Claude subscription, no API key), used by the functional testing agent and the independent reviewer workflows.
