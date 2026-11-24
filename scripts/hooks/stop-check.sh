#!/usr/bin/env bash
command -v uv >/dev/null || exit 0
[ -n "$GITHUB_ACTIONS" ] && exit 0
git fetch -q origin main 2>/dev/null
changed=$( { git diff --name-only origin/main...HEAD; git diff --name-only HEAD; } 2>/dev/null | grep -E '\.py$|^pyproject\.toml$' )
[ -z "$changed" ] && exit 0
skip=()
udevadm verify --help >/dev/null 2>&1 || skip=(--deselect tests/test_arduino_udev_functional.py::test_rendered_default_rule_passes_udevadm_verify)
out=$( { uv run -q ruff check . && uv run -q ruff format --check . && uv run -q pytest -q -x --tb=short "${skip[@]}"; } 2>&1 ) && exit 0
echo "Lint or tests fail; fix before stopping:" >&2
echo "$out" | tail -n 40 >&2
exit 2
