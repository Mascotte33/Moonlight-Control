#!/usr/bin/env bash
command -v uv >/dev/null || exit 0
[ -n "$GITHUB_ACTIONS" ] && exit 0
input=""
[ -t 0 ] || input=$(cat)
active=$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stop_hook_active", False))' 2>/dev/null)
if [ "$active" = "True" ]; then
  echo "stop-check skipped: stop_hook_active" >&2
  exit 0
fi
cd "$(git rev-parse --show-toplevel)" || exit 0
git fetch -q origin main 2>/dev/null
changed=$( { git diff --name-only origin/main...HEAD; git diff --name-only HEAD; git ls-files --others --exclude-standard --full-name -- :/; } 2>/dev/null | grep -E '\.py$|^pyproject\.toml$|^uv\.lock$' )
[ -z "$changed" ] && exit 0
skip=()
udevadm verify --help >/dev/null 2>&1 || skip=(-k "not udevadm_verify")
out=$( { uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto --dist worksteal "${skip[@]}"; } 2>&1 ) && exit 0
echo "Lint or tests fail; fix before stopping:" >&2
echo "$out" | tail -n 40 >&2
exit 2
