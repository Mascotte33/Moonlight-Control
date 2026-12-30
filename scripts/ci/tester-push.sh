#!/usr/bin/env bash
set -euo pipefail
: "${TESTER_HEAD:?}" "${TESTER_BRANCH:?}" "${TESTER_ISSUE:?}"
git reset -q --soft "$TESTER_HEAD"
mapfile -d '' -t staged < <(git diff --cached --no-renames --name-only -z)
wait "$!"
outside=()
for p in "${staged[@]}"; do
  if [[ "$p" == .* ]] || [[ ! "$p" =~ (^|/)tests/ ]]; then outside+=("$p"); fi
done
if [ "${#outside[@]}" -gt 0 ]; then
  echo "nothing pushed: not a test file, unstage with git restore --staged: ${outside[*]}" >&2
  exit 1
fi
git commit -q -m "test: functional coverage for #$TESTER_ISSUE"
git push -q origin "HEAD:refs/heads/$TESTER_BRANCH"
