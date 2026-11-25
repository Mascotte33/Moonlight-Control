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
comments=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[].body')
since=$(grep -o 'reviewed-sha: [0-9a-f]\{40\}' <<<"$comments" | tail -n1 | cut -d' ' -f2 || true)
reviewed=false
tested=false
if grep -q "reviewed-sha: $head" <<<"$comments"; then reviewed=true; fi
if grep -q "tested-sha: $head" <<<"$comments"; then tested=true; fi
own_head=false
subject=$(gh api "repos/$repo/commits/$head" --jq .commit.message)
case "${subject%%$'\n'*}" in
  "test: functional coverage for #"*) own_head=true ;;
esac
{
  echo "draft=$draft"
  echo "head=$head"
  echo "risk=$risk"
  echo "testable=$testable"
  echo "since=$since"
  echo "reviewed=$reviewed"
  echo "tested=$tested"
  echo "own_head=$own_head"
} >>"$GITHUB_OUTPUT"
