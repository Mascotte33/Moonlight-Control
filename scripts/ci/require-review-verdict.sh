#!/usr/bin/env bash
set -euo pipefail
pr="$1"
head="$2"
outcome="${3:-check}"
repo="$GITHUB_REPOSITORY"
verdict="$(dirname "${BASH_SOURCE[0]}")/verdict.py"
status() { bash "$(dirname "${BASH_SOURCE[0]}")/verdict-status.sh" review "$head" "$1"; }
value=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[]' | python3 "$verdict" review "$head" | jq -r '.value | select(. == "APPROVE" or . == "CHANGES-REQUESTED") // ""')
if [ -n "$value" ]; then
  echo "missing=false" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "verdict present for $head"
  status "$value"
  exit 0
fi
if [ "$outcome" = "check" ]; then
  echo "missing=true" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "no verdict yet for $head"
  status ""
  exit 0
fi
why="the reviewer finished twice without a verdict for this head"
if [ "$outcome" = "skipped" ]; then
  why="the first attempt left no verdict for this head and the second attempt was not started"
fi
gh pr comment "$pr" --body "REVIEW: INFRA ($why, postman reruns it once; last agent step outcome: $outcome)
<!-- reviewer-fallback-sha: $head -->" >/dev/null
echo "posted fallback INFRA for $head"
status INFRA
