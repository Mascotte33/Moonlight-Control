# PR review and functional test triggers

After CI goes green on a pull request, the reviewer and the functional tester run for the new head SHA no
matter who pushed it (a person, the builder bot, or a CI rerun). Each runs at most once per head SHA, never on
drafts, and the tester always leaves a `FUNCTIONAL-TEST:` verdict for that SHA.

## Sub-features

- `ai-any-actor` the job condition has no actor filter; bot pushes and reruns trigger both jobs.
- `ai-green-pr-only` both jobs still need `workflow_run.event == pull_request`, CI success and a linked PR
  (the job `if:` is pinned word for word).
- `gate-decision` `pr-gate.sh` is the only judge of whether a verdict is valid for the head. It outputs
  one decision per workflow: `test_action` (`agent`, `carry`, `skip`, `fallback`, `none`) and `review_action`
  (`agent`, `carry`, `none`) with `carry_test`, `carry_review`, `carry_from` and `carry_why`. `none` means a draft
  or a verdict already present for the head. Both workflows branch only on these: `agent` starts the agent,
  `carry` posts the carried verdict with the head's SHA marker, `skip` posts SKIPPED, `fallback` posts the
  bot-head FAIL. Every gated step's `if:` is one `steps.gate.outputs.<key> == '<decision>'` test (several joined
  by `||` in parentheses), optionally after `!cancelled() &&` or `always() &&`; the other gate outputs (`draft`,
  `tested`, `own_head`, `bot_head`, ...) are diagnostics no step reads. `require-test-verdict.sh` and postman
  never re-derive a carry.
- `ai-no-drafts` on a draft `pr-gate.sh` reports `test_action`/`review_action=none`, so no gated step runs.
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
  head and decides `none`; the agent step is then skipped, so nothing loops. Other authors and quoted verdicts never count.
- `ai-own-commit` the head is not retested only when its subject starts `test: functional coverage for #<n>`,
  its GitHub author is one of those bots, it is not a merge, `git diff --no-renames --name-only <parent> <head>`
  in the checkout lists only paths inside a `tests/` directory anywhere (e.g. `tests/`, `infra/ansible/tests/`;
  never under a top-level dot directory such as `.github/` or `.claude/`; a rename out of `src/` shows the
  deleted `src/` path), and its parent has a trusted PASS or FAIL; the gate then reports `test_action=carry` with that parent
  verdict and, when the parent has a trusted review, `review_action=carry` with it, both posted with the new
  head's SHA marker. Anything else, including a head missing from the checkout, runs the tester.
- `ai-bot-head` claude-code-action refuses runs whose `github.actor` is a bot. The tester gate gets
  `ACTOR=${{ github.actor }}` and reports `test_action=fallback` for a `[bot]` actor when the head is neither the
  tester's own commit nor a carried merge of the base branch; the tester agent is then skipped and `require-test-verdict.sh` posts `FUNCTIONAL-TEST: FAIL (head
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

- **Trigger matrix.** `uv run pytest -q tests/test_ai_job_triggers.py` runs the real `pr-gate.sh` on fake
  repos (draft, new code, head verdict, own commit, docs only, merge of main, bot head) and checks which steps
  its decision starts, through `tests/workflow_steps.py`, which rejects any gated `if:` that reads more than the
  decision. Job, `check` and `retry` conditions are pinned word for word; there is no expression evaluator.
- **Gate outputs.** `uv run pytest -q tests/test_pr_gate_functional.py` covers `reviewed`, `tested`, `own_head`
  (any `tests/` directory) and `bot_head`.
- **Gate decision.** `uv run pytest -q tests/test_pr_gate_decision.py` builds real git repos and checks every
  `test_action`/`review_action`: patch-id carry on a merge of main (and `agent` when the merge edits the patch),
  own-head carry of the parent's test and review (and `agent` without a trusted parent verdict), `fallback` for a bot head,
  `none` for a head verdict and for a draft, and `skip`.
- **Verdict rule.** `uv run pytest -q tests/test_verdict.py` drives `verdict.py` through stdin/stdout: every
  value, quoted and mid-line text, untrusted authors, wrong or missing SHA, newest wins, unknown value exits 2.
  By hand: `echo '[{"user":{"login":"claude[bot]"},"body":"Merge needs FUNCTIONAL-TEST: PASS\ntested-sha: abc"}]' | python3 scripts/ci/verdict.py test abc`
  prints `{"value": null}`.
- **Verdict fallback.** `uv run pytest -q tests/test_require_test_verdict.py` covers present, missing
  and bot-head verdicts, and that it never carries a parent verdict itself.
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
