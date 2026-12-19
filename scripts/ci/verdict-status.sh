#!/usr/bin/env bash
set -euo pipefail
kind="$1"
head="$2"
value="${3:-}"
repo="$GITHUB_REPOSITORY"
case "$kind" in
  test)
    context=functional-test
    case "$value" in
      PASS | SKIPPED) state=success ;;
      "") state=pending ;;
      *) state=failure ;;
    esac ;;
  review)
    context=review
    case "$value" in
      APPROVE) state=success ;;
      "") state=pending ;;
      *) state=failure ;;
    esac ;;
  *)
    echo "verdict-status.sh: unknown kind '$kind', expected test or review" >&2
    exit 2 ;;
esac
if [[ ! "$head" =~ ^[0-9a-f]{40}$ ]]; then
  echo "verdict-status.sh: head '$head' is not a commit sha" >&2
  exit 2
fi
description="${value:-no verdict yet}"
args=(-f "state=$state" -f "context=$context" -f "description=$context: ${description:0:120}")
if [ -n "${GITHUB_RUN_ID:-}" ]; then
  args+=(-f "target_url=${GITHUB_SERVER_URL:-https://github.com}/$repo/actions/runs/$GITHUB_RUN_ID")
fi
gh api -X POST "repos/$repo/statuses/$head" "${args[@]}" >/dev/null
echo "$context status $state for $head"
