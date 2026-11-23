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
    docs/*|*.md|.claude/agents/*|.github/*) ;;
    "") ;;
    *) testable=true ;;
  esac
done <<<"$files"
since=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[].body' \
  | grep -o 'reviewed-sha: [0-9a-f]\{40\}' | tail -n1 | cut -d' ' -f2 || true)
{
  echo "draft=$draft"
  echo "head=$head"
  echo "risk=$risk"
  echo "testable=$testable"
  echo "since=$since"
} >>"$GITHUB_OUTPUT"
