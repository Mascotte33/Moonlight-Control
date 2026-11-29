#!/usr/bin/env bash
set -euo pipefail
pr="$1"
head="$2"
outcome="${3:-unknown}"
parent="${4:-}"
repo="$GITHUB_REPOSITORY"
case "$(gh pr view "$pr" --json state --jq .state)" in MERGED | CLOSED)
  echo "PR $pr is not open, no fallback verdict"
  exit 0 ;;
esac
trusted='["claude[bot]","github-actions[bot]"]'
bodies=$(gh api --paginate "repos/$repo/issues/$pr/comments" \
  --jq ".[] | select(.user.login as \$u | $trusted | index(\$u)) | .body | @json")
verdict_for() {
  jq -r -s --arg m "tested-sha: $1" \
    '[.[] | select(contains($m)) | match("(?m)^FUNCTIONAL-TEST: (PASS|FAIL|SKIPPED)"; "g").captures[0].string] | last // ""' \
    <<<"$bodies"
}
if [ -n "$(verdict_for "$head")" ]; then
  echo "missing=false" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "verdict present for $head"
  exit 0
fi
if [ "$outcome" = "check" ]; then
  echo "missing=true" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "no verdict yet for $head"
  exit 0
fi
if [ "$outcome" = "own-head" ]; then
  last=""
  if [ -n "$parent" ]; then last=$(verdict_for "$parent"); fi
  [ -n "$last" ] || last=FAIL
  gh pr comment "$pr" --body "FUNCTIONAL-TEST: $last (carried over from $parent: the head only adds the tester's own tests)
<!-- tested-sha: $head -->"
  echo "carried $last to $head"
  exit 0
fi
if [ "$outcome" = "bot-head" ]; then
  gh pr comment "$pr" --body "FUNCTIONAL-TEST: FAIL (head $head was pushed by a bot and is not the tester's own tests-only commit, so the tester does not run on it; push a new commit from the builder or owner account to get a verdict)
<!-- tester-fallback-sha: $head -->"
  echo "posted bot-head FAIL for $head"
  exit 0
fi
gh pr comment "$pr" --body "FUNCTIONAL-TEST: INFRA (the tester finished without a verdict for this head, postman reruns it once; agent step outcome: $outcome)
<!-- tester-fallback-sha: $head -->"
echo "posted fallback INFRA for $head"
