#!/usr/bin/env bash
set -euo pipefail
pr="$1"
head="$2"
outcome="${3:-check}"
repo="$GITHUB_REPOSITORY"
trusted='["claude[bot]","github-actions[bot]"]'
bodies=$(gh api --paginate "repos/$repo/issues/$pr/comments" \
  --jq ".[] | select(.user.login as \$u | $trusted | index(\$u)) | .body | @json")
if jq -e -s --arg m "reviewed-sha: $head" \
  'any(.[]; test("(?m)^REVIEW: (APPROVE|CHANGES-REQUESTED)") and contains($m))' <<<"$bodies" >/dev/null; then
  echo "missing=false" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "verdict present for $head"
  exit 0
fi
if [ "$outcome" = "check" ]; then
  echo "missing=true" >>"${GITHUB_OUTPUT:-/dev/null}"
  echo "no verdict yet for $head"
  exit 0
fi
gh pr comment "$pr" --body "REVIEW: CHANGES-REQUESTED (the reviewer finished twice without a verdict for this head; last agent step outcome: $outcome)
<!-- reviewer-fallback-sha: $head -->"
echo "posted fallback CHANGES-REQUESTED for $head"
