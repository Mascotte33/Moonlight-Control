---
name: run-fake-stack
description: Start the fake bot and the agent locally and check they talk to each other. Use to demo or debug without the game or machine.
---
1. `uv run mlc-fake-bot --scenario ${SCENARIO:-hunt} &` (scenarios: hunt, low_hp, stuck, black_frame, arduino_lost)
2. `uv run mlc-agent &`
3. `curl -s localhost:8787/health` must report `"bot": "ok"`; `curl -s localhost:8787/state` shows the snapshot.
4. Stop both background processes when done.
