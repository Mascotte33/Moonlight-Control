#!/usr/bin/env bash
set -euo pipefail
pr="$1"
repo="$GITHUB_REPOSITORY"
info=$(gh api "repos/$repo/pulls/$pr")
draft=$(jq -r .draft <<<"$info")
head=$(jq -r .head.sha <<<"$info")
risk=$(jq -r 'if any(.labels[]; .name == "safety-critical") then "high" else "low" end' <<<"$info")
files=$(gh api --paginate "repos/$repo/pulls/$pr/files" --jq '.[].filename')
testable=false
while IFS= read -r f; do
  case "$f" in
    docs/*|*.md|.claude/agents/*) ;;
    "") ;;
    *) testable=true ;;
  esac
done <<<"$files"
trusted='["claude[bot]","github-actions[bot]"]'
bodies=$(gh api --paginate "repos/$repo/issues/$pr/comments" \
  --jq ".[] | select(.user.login as \$u | $trusted | index(\$u)) | .body | @json")
has_verdict() {
  jq -e -s --arg v "(?m)^$1: ($2)" --arg m "$3-sha: $4" \
    'any(.[]; test($v) and contains($m))' <<<"$bodies" >/dev/null
}
since=$(jq -r -s '[.[] | match("reviewed-sha: ([0-9a-f]{40})"; "g").captures[0].string] | last // ""' <<<"$bodies")
reviewed=false
tested=false
if has_verdict REVIEW "APPROVE|CHANGES-REQUESTED" reviewed "$head"; then reviewed=true; fi
if has_verdict FUNCTIONAL-TEST "PASS|FAIL|SKIPPED" tested "$head"; then tested=true; fi
parent=""
subject=""
changed=""
if ids=$(git rev-list --parents -n1 "$head" 2>/dev/null); then
  read -r -a ids <<<"$ids"
  if [ "${#ids[@]}" -eq 2 ]; then
    parent="${ids[1]}"
    subject=$(git log -1 --format=%s "$head")
    changed=$(git diff --no-renames --name-only "$parent" "$head" 2>/dev/null || true)
  fi
fi
tests_only=false
if [ -n "$changed" ] && ! grep -qv '^tests/' <<<"$changed"; then tests_only=true; fi
own_head=false
if [ "$tests_only" = true ] && [[ "$subject" == "test: functional coverage for #"* ]] \
  && author=$(gh api "repos/$repo/commits/$head" --jq '.author.login // ""') \
  && jq -e --arg a "$author" --argjson t "$trusted" '$t | index($a)' <<<null >/dev/null \
  && has_verdict FUNCTIONAL-TEST "PASS|FAIL" tested "$parent"; then
  own_head=true
fi
{
  echo "draft=$draft"
  echo "head=$head"
  echo "risk=$risk"
  echo "testable=$testable"
  echo "since=$since"
  echo "reviewed=$reviewed"
  echo "tested=$tested"
  echo "own_head=$own_head"
  echo "parent=$parent"
} >>"$GITHUB_OUTPUT"
