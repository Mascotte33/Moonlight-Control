#!/usr/bin/env bash
set -euo pipefail
: "${TESTER_HEAD:?}" "${TESTER_BRANCH:?}" "${TESTER_ISSUE:?}"
git reset -q --soft "$TESTER_HEAD"
git commit -q -m "test: functional coverage for #$TESTER_ISSUE"
git push -q origin "HEAD:refs/heads/$TESTER_BRANCH"
