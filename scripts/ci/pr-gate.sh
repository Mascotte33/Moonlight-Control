#!/usr/bin/env bash
set -euo pipefail
pr="$1"
repo="$GITHUB_REPOSITORY"
info=$(gh api "repos/$repo/pulls/$pr")
draft=$(jq -r .draft <<<"$info")
head=$(jq -r .head.sha <<<"$info")
risk=$(jq -r 'if any(.labels[]; .name == "safety-critical") then "high" else "low" end' <<<"$info")
ci_green=false
if [ -n "${RUN_ID:-}" ] && [ "${RUN_SHA:-}" = "$head" ]; then
  passed=$(gh api "repos/$repo/actions/runs/$RUN_ID/jobs" --jq '[.jobs[] | select(.conclusion == "success")] | length' || echo 0)
  if [ "${passed:-0}" -gt 0 ] 2>/dev/null; then ci_green=true; fi
fi
files=$(gh api --paginate "repos/$repo/pulls/$pr/files" --jq '.[].filename')
testable=false
while IFS= read -r f; do
  case "$f" in
    docs/*|*.md|.claude/agents/*) ;;
    "") ;;
    *) testable=true ;;
  esac
done <<<"$files"
verdict="$(dirname "${BASH_SOURCE[0]}")/verdict.py"
trusted=$(python3 "$verdict" trusted)
comments=$(gh api --paginate "repos/$repo/issues/$pr/comments" --jq '.[]')
verdict_of() {
  python3 "$verdict" "$1" "$3" <<<"$comments" | jq -r --arg ok "$2" '.value | select(. != null and test("^(" + $ok + ")$")) // ""'
}
since=$(python3 "$verdict" reviewed-sha <<<"$comments" | jq -r '.value // ""')
reviewed=false
tested=false
head_review=$(verdict_of review "APPROVE|CHANGES-REQUESTED" "$head")
head_test=$(verdict_of test "PASS|FAIL|SKIPPED" "$head")
if [ -n "$head_review" ]; then reviewed=true; fi
if [ -n "$head_test" ]; then tested=true; fi
parent=""
subject=""
changed=()
if ids=$(git rev-list --parents -n1 "$head" 2>/dev/null); then
  read -r -a ids <<<"$ids"
  if [ "${#ids[@]}" -eq 2 ]; then
    parent="${ids[1]}"
    subject=$(git log -1 --format=%s "$head")
    mapfile -d '' -t changed < <(git diff --no-renames --name-only -z "$parent" "$head" 2>/dev/null)
    wait "$!" || changed=()
  fi
fi
tests_only=false
if [ "${#changed[@]}" -gt 0 ]; then
  tests_only=true
  for p in "${changed[@]}"; do
    if [[ "$p" == .* ]] || [[ ! "$p" =~ (^|/)tests/ ]]; then tests_only=false; fi
  done
fi
parent_test=""
if [ -n "$parent" ]; then parent_test=$(verdict_of test "PASS|FAIL" "$parent"); fi
own_commit=false
if [ "$tests_only" = true ] && [[ "$subject" == "test: functional coverage for #"* ]] \
  && author=$(gh api "repos/$repo/commits/$head" --jq '.author.login // ""') \
  && jq -e --arg a "$author" --argjson t "$trusted" '$t | index($a)' <<<null >/dev/null; then
  own_commit=true
fi
own_head=false
if [ "$own_commit" = true ] && [ -n "$parent_test" ]; then own_head=true; fi
patch_of() { git diff "$@" | git patch-id --stable | cut -d' ' -f1; }
base=$(jq -r '.base.ref // "main"' <<<"$info")
carry_from=""
carry_review=""
carry_test=""
if ids=$(git rev-list --parents -n1 "$head" 2>/dev/null); then
  read -r -a ids <<<"$ids"
  if [ "${#ids[@]}" -eq 3 ] && git merge-base --is-ancestor "${ids[2]}" "origin/$base" 2>/dev/null \
    && fork=$(git merge-base "${ids[1]}" "${ids[2]}") \
    && [ -n "$(patch_of "$fork" "${ids[1]}")" ] \
    && [ "$(patch_of "$fork" "${ids[1]}")" = "$(patch_of "${ids[2]}" "$head")" ]; then
    carry_from="${ids[1]}"
    carry_review=$(verdict_of review "APPROVE|CHANGES-REQUESTED" "$carry_from")
    carry_test=$(verdict_of test "PASS|FAIL|SKIPPED" "$carry_from")
  fi
fi
carry_why=""
if [ -n "$carry_from" ]; then carry_why="the head only merges the base branch, the PR's own patch is unchanged"; fi
if [ -z "$carry_from" ] && [ -n "$since" ] && [ "$since" != "$head" ]; then
  git fetch -q --no-tags origin "$since" 2>/dev/null || true
fi
if [ -z "$carry_from" ] && [ -n "$since" ] && [ "$since" != "$head" ] \
  && git cat-file -e "$since^{commit}" 2>/dev/null \
  && old_base=$(git merge-base "$since" "origin/$base" 2>/dev/null) \
  && new_base=$(git merge-base "$head" "origin/$base" 2>/dev/null) \
  && [ -z "$(git rev-list --merges "$new_base..$head")" ] \
  && ranges=$(git range-diff --no-color --no-dual-color "$old_base..$since" "$new_base..$head" 2>/dev/null) \
  && [ -n "$ranges" ] \
  && ! grep -qv '^ *[0-9]*: *[0-9a-f]* = ' <<<"$ranges"; then
  carry_from="$since"
  carry_review=$(verdict_of review "APPROVE|CHANGES-REQUESTED" "$carry_from")
  carry_test=$(verdict_of test "PASS|FAIL|SKIPPED" "$carry_from")
  carry_why="the head is a rebase, git range-diff shows every commit unchanged"
fi
if [ "$own_head" = true ]; then
  carry_from="$parent"
  carry_test="$parent_test"
  carry_review=$(verdict_of review "APPROVE|CHANGES-REQUESTED" "$parent" || true)
  carry_why="the head only adds the tester's own tests"
fi
bot_head=false
if [ "$own_head" = false ] && [[ "${ACTOR:-}" == *"[bot]" ]]; then bot_head=true; fi
if [ "$draft" != false ]; then
  test_action=none
  review_action=none
elif [ "$ci_green" != true ]; then
  test_action=none
  review_action=none
else
  if [ "$tested" = true ]; then test_action=none
  elif [ "$testable" = false ]; then test_action=skip
  elif [ -n "$carry_test" ]; then test_action=carry
  elif [ "$bot_head" = true ]; then test_action=fallback
  else test_action=agent
  fi
  if [ "$reviewed" = true ]; then review_action=none
  elif [ -n "$carry_review" ]; then review_action=carry
  else review_action=agent
  fi
fi
{
  echo "test_action=$test_action"
  echo "review_action=$review_action"
  echo "carry_why=$carry_why"
  echo "ci_green=$ci_green"
  echo "carry_from=$carry_from"
  echo "carry_review=$carry_review"
  echo "carry_test=$carry_test"
  echo "draft=$draft"
  echo "head=$head"
  echo "risk=$risk"
  echo "testable=$testable"
  echo "since=$since"
  echo "reviewed=$reviewed"
  echo "tested=$tested"
  echo "own_head=$own_head"
  echo "own_commit=$own_commit"
  echo "bot_head=$bot_head"
  echo "parent=$parent"
} >>"$GITHUB_OUTPUT"
