#!/usr/bin/env bash
set -euo pipefail
pr="$1"
head="$2"
outcome="${3:-unknown}"
repo="$GITHUB_REPOSITORY"
bodies=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[].body | @json')
verdict_re='FUNCTIONAL-TEST: (PASS|FAIL|SKIPPED)'
if jq -e --arg h "tested-sha: $head" --arg v "$verdict_re" -s \
  'any(.[]; test($v) and contains($h))' <<<"$bodies" >/dev/null; then
  echo "verdict present for $head"
  exit 0
fi
if [ "$outcome" = "own-head" ]; then
  last=$(jq -r -s --arg v "$verdict_re" '[.[] | match($v; "g").captures[0].string] | last // "FAIL"' <<<"$bodies")
  gh pr comment "$pr" --body "FUNCTIONAL-TEST: $last (carried over: the head only adds the tester's own tests)
<!-- tested-sha: $head -->"
  echo "carried $last to $head"
  exit 0
fi
gh pr comment "$pr" --body "FUNCTIONAL-TEST: FAIL (the tester finished without a verdict for this head; agent step outcome: $outcome)
<!-- tester-fallback-sha: $head -->"
echo "posted fallback FAIL for $head"
