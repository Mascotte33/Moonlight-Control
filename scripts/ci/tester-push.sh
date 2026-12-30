#!/usr/bin/env bash
set -euo pipefail
: "${TESTER_HEAD:?}" "${TESTER_BRANCH:?}" "${TESTER_ISSUE:?}"
git reset -q --soft "$TESTER_HEAD"
staged=$(git diff --cached --no-renames --name-only)
outside=()
while IFS= read -r p; do
  if [[ -n "$p" ]] && { [[ "$p" == .* ]] || [[ ! "$p" =~ (^|/)tests/ ]]; }; then outside+=("$p"); fi
done <<<"$staged"
if [ "${#outside[@]}" -gt 0 ]; then
  echo "nothing pushed: not a test file, unstage with git restore --staged: ${outside[*]}" >&2
  exit 1
fi
git commit -q -m "test: functional coverage for #$TESTER_ISSUE"
git push -q origin "HEAD:refs/heads/$TESTER_BRANCH"
