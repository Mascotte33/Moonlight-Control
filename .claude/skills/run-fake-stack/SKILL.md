---
name: run-fake-stack
description: Start the fake bot and the agent locally and check they talk to each other. Use to demo or debug without the game or machine.
---
1. `uv run mlc-fake-bot --scenario ${SCENARIO:-hunt} &` (scenarios: hunt, low_hp, stuck, black_frame, arduino_lost)
2. `export MLC_TOKEN=$(openssl rand -hex 32); uv run mlc-agent &` (the agent refuses to start without it)
3. `curl -s localhost:8787/health` must report `"bot": "ok"`; `curl -s -H "Authorization: Bearer $MLC_TOKEN" localhost:8787/state` shows the snapshot.
4. Stop both background processes when done.
