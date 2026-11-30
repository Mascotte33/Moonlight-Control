# PR review and functional test triggers

After CI goes green on a pull request, the reviewer and the functional tester run for the new head SHA no
matter who pushed it (a person, the builder bot, or a CI rerun). Each runs at most once per head SHA, never on
drafts, and the tester always leaves a `FUNCTIONAL-TEST:` verdict for that SHA.

## Sub-features

- `ai-any-actor` the job condition has no actor filter; bot pushes and reruns trigger both jobs.
- `ai-green-pr-only` both jobs still need `workflow_run.event == pull_request`, CI success and a linked PR.
- `ai-no-drafts` the agent steps are skipped while `pr-gate.sh` reports `draft=true`.
- `verdict-rule` `scripts/ci/verdict.py <test|review> <head-sha>` (stdlib Python, comments JSON on stdin, prints
  `{"value": ...}`) is the only verdict parser. A comment counts only when its author is `claude[bot]` or
  `github-actions[bot]`, a line starts with `FUNCTIONAL-TEST: <VALUE>` / `REVIEW: <VALUE>` and it holds
  `tested-sha: <sha>` / `reviewed-sha: <sha>` for that SHA; the newest wins. Allowed values: PASS, FAIL, INFRA,
  SKIPPED / APPROVE, CHANGES-REQUESTED. Any other value from a trusted author for that SHA exits 2, never "no
  verdict". `pr-gate.sh`, `require-test-verdict.sh`, `require-review-verdict.sh`, postman, the panel and
  status snapshot all ask it; `pr-metrics.py` and `progress-snapshot.py` import its line grammar.
  `verdict.py reviewed-sha` gives the newest trusted `reviewed-sha` marker, which `pr-gate.sh` reports as `since`.
  Input may be one array, `--slurp` pages or NDJSON; a marker must not be part of a longer name (`not-tested-sha`).
- `ai-once-per-sha` `pr-gate.sh` reports `reviewed`/`tested=true` when `verdict.py` finds a verdict for the
  head; the agent step is then skipped, so nothing loops. Other authors and quoted verdicts never count.
- `ai-own-commit` the head is not retested only when its subject starts `test: functional coverage for #<n>`,
  its GitHub author is one of those bots, it is not a merge, `git diff --no-renames --name-only <parent> <head>`
  in the checkout lists only paths inside a `tests/` directory anywhere (e.g. `tests/`, `infra/ansible/tests/`;
  never under a top-level dot directory such as `.github/` or `.claude/`; a rename out of `src/` shows the
  deleted `src/` path), and its parent has a trusted PASS or FAIL; that parent verdict is carried over with
  the new `tested-sha`. Anything else, including a head missing from the checkout, runs the tester.
- `ai-bot-head` claude-code-action refuses runs whose `github.actor` is a bot. The tester gate gets
  `ACTOR=${{ github.actor }}` and reports `bot_head=true` for a `[bot]` actor when the head is not the tester's
  own commit; the tester agent is then skipped and `require-test-verdict.sh` posts `FUNCTIONAL-TEST: FAIL (head
  ... was pushed by a bot ...)` with `tester-fallback-sha`, so a later builder or owner push retests. The tester
  never sets `allowed_bots`, so its own push cannot restart it. The reviewer sets
  `allowed_bots: claude,github-actions`; it has `contents: read` and comments do not trigger CI, so no loop.
- `ai-verdict-always` `require-test-verdict.sh` runs after the tester unless cancelled and posts
  `FUNCTIONAL-TEST: INFRA` with `tester-fallback-sha` when no verdict exists for the head; postman reruns the tester once per head and reports STALLED if it stays INFRA. A PR already merged or closed gets no fallback.

## How to get to it (user POV)

- Push to a non-draft PR branch (or rerun CI); after CI passes, the `Independent review` and
  `Functional testing agent` runs appear under Actions and each posts a comment for that head SHA.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. These are CI workflows, so the proof is the test suite plus
  `actionlint`; the bot is only checked to be untouched.

- **Trigger matrix.** `uv run pytest -q tests/test_ai_job_triggers.py` evaluates each job `if` for bot, human
  and rerun actors and for red CI, push to main and no PR.
- **Gate outputs.** `uv run pytest -q tests/test_pr_gate_functional.py` covers `reviewed`, `tested`, `own_head`
  (any `tests/` directory) and `bot_head`.
- **Verdict rule.** `uv run pytest -q tests/test_verdict.py` drives `verdict.py` through stdin/stdout: every
  value, quoted and mid-line text, untrusted authors, wrong or missing SHA, newest wins, unknown value exits 2.
  By hand: `echo '[{"user":{"login":"claude[bot]"},"body":"Merge needs FUNCTIONAL-TEST: PASS\ntested-sha: abc"}]' | python3 scripts/ci/verdict.py test abc`
  prints `{"value": null}`.
- **Verdict fallback.** `uv run pytest -q tests/test_require_test_verdict.py` covers present, missing,
  carried and bot-head verdicts.
- **Lint.** `uv run actionlint` passes.
- **Safety.** `mlc-verify http /state ai-checks-state`; `live_mode` is `false`.

## Gotchas

- Both workflows copy `verdict.py` next to the scripts they take from the default branch; a script without it
  next to it fails loudly.
- Both workflows run `pr-gate.sh` and `require-test-verdict.sh` from the default branch, not the PR, so a PR that
  changes them is gated by the old copy until it merges; missing outputs read as "not yet run".
- A rerun of CI on a head that already has a real verdict does not run the agent again; a fallback FAIL does
  not count as a verdict, so a rerun after it does retest.
- A newer push cancels the older run; a cancelled run posts no fallback.
