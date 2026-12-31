#!/usr/bin/env bash
set -euo pipefail
pr="$1"
head="$2"
outcome="${3:-unknown}"
repo="$GITHUB_REPOSITORY"
case "$(gh pr view "$pr" --json state --jq .state)" in MERGED | CLOSED)
  echo "PR $pr is not open, no fallback verdict"
  exit 0 ;;
esac
verdict="$(dirname "${BASH_SOURCE[0]}")/verdict.py"
status() { bash "$(dirname "${BASH_SOURCE[0]}")/verdict-status.sh" test "$head" "$1"; }
comments=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[]')
verdict_for() {
  python3 "$verdict" test "$1" <<<"$comments" | jq -r '.value | select(. == "PASS" or . == "FAIL" or . == "SKIPPED") // ""'
}
found=$(verdict_for "$head")
if [ -n "$found" ]; then
  echo "missing=false" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "verdict present for $head"
  status "$found"
  exit 0
fi
if [ "$outcome" = "check" ]; then
  echo "missing=true" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "no verdict yet for $head"
  status ""
  exit 0
fi
if [ "$outcome" = "bot-head" ] && [ "${OWN_COMMIT:-}" = true ]; then
  gh pr comment "$pr" --body "FUNCTIONAL-TEST: INFRA (head $head is the tester's own tests-only commit, pushed before a PASS or FAIL for its parent; this head has no verdict yet)
<!-- tester-fallback-sha: $head -->" >/dev/null
  echo "posted own-commit INFRA for $head"
  status INFRA
  exit 0
fi
if [ "$outcome" = "bot-head" ]; then
  gh pr comment "$pr" --body "FUNCTIONAL-TEST: FAIL (head $head was pushed by a bot and is not the tester's own tests-only commit, so the tester does not run on it; push a new commit from the builder or owner account to get a verdict)
<!-- tester-fallback-sha: $head -->" >/dev/null
  echo "posted bot-head FAIL for $head"
  status FAIL
  exit 0
fi
why="the tester finished without a verdict for this head"
if [ "$outcome" = "skipped" ]; then
  why="the first attempt left no verdict for this head and the second attempt was not started"
fi
gh pr comment "$pr" --body "FUNCTIONAL-TEST: INFRA ($why, postman reruns it once; agent step outcome: $outcome)
<!-- tester-fallback-sha: $head -->" >/dev/null
echo "posted fallback INFRA for $head"
status INFRA
