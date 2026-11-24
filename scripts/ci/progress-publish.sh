#!/usr/bin/env bash
set -euo pipefail

gif="${1:?path to gif}"
day="${2:?date YYYY-MM-DD}"
keep="${KEEP:-12}"
branch="${DATA_BRANCH:-agent-data}"
remote="${DATA_REMOTE:-origin}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp "$gif" "$work/new.gif"

if git ls-remote --exit-code --heads "$remote" "$branch" >/dev/null 2>&1; then
  git fetch -q "$remote" "$branch"
  git checkout -q -B "$branch" "$remote/$branch"
else
  git checkout -q --orphan "$branch"
  git rm -rfq . 2>/dev/null || true
fi

mkdir -p progress
cp "$work/new.gif" "progress/$day.gif"
ls progress/*.gif | sort | head -n "-$keep" | xargs -r git rm -q --
git add progress
git -c user.name="progress-gif" -c user.email="actions@users.noreply.github.com" \
  commit -qm "progress: $day"
git push -q "$remote" "$branch"
