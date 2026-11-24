#!/usr/bin/env bash
command -v uv >/dev/null || exit 0
file=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))' 2>/dev/null)
[[ "$file" == *.py ]] || exit 0
uv run -q ruff format -q "$file"
uv run -q ruff check -q --fix "$file" >&2 || exit 2
