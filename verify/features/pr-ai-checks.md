# PR review and functional test triggers

After CI goes green on a pull request, the reviewer and the functional tester run for the new head SHA no
matter who pushed it (a person, the builder bot, or a CI rerun). Each runs at most once per head SHA, never on
drafts, and the tester always leaves a `FUNCTIONAL-TEST:` verdict for that SHA.

## Sub-features

- `ci-ready-only` `ci.yml` listens to `opened`, `synchronize`, `reopened` and `ready_for_review`; its
  `python`, `ansible` and `ansible-role` jobs are skipped while the PR is a draft, so CI runs first when the PR
  turns ready and again on every push to a ready PR (fix rounds, postman's branch updates). A draft run gets
  its own concurrency group (`ci-draft-<run_id>`), so it never cancels a ready run; ready runs of one PR still
  cancel each other.
- `ci-chromium-deps` the `python-tests` and `ansible` jobs run `scripts/ci/chromium-deps.sh` as its own step
  (`timeout-minutes: 7`). It installs nothing when Chromium's system packages are present (pending upgrades do
  not count). A first check cut off after 20 s on a loaded runner is run once more with up to 60 s, inside the
  same budget, before anything else is asked for. Otherwise it needs passwordless sudo and waits for a `flock` on `/var/lib/dpkg`, so jobs on one
  machine install one at a time; a job that waited checks again and passes without installing if the other job
  did the work. It then tries `playwright install-deps chromium` up to 3 times, 90 s each, with a pause of up to
  15 s between tries. All of it, the wait included, fits in 390 s, so the script ends before the step limit and
  can always name what is missing. If the lock is never released, packages are still missing, or the check cannot tell, the step fails with
  `::error title=Chromium system packages::... Missing: ...` and no test runs.
- `feature-docs-gate` `feature-docs.yml` fails a ready PR that changes user-facing paths (`src/mlc/`, ansible roles, group_vars and top-level playbooks, `contract/`, workflows, `mlc-verify`, `phase-report.py`, `phase-close.py`) without touching `verify/features/`. The `no-feature-change` label skips it; the workflow also runs on `labeled`/`unlabeled`, so adding the label re-runs only this check. A draft run
  gets its own concurrency group (`feature-docs-draft-<run_id>`), so its skipped job never cancels the run of the
  ready PR; ready runs of one PR (label changes included) still replace each other.
- `ci-main-smoke` a push to main runs only the `smoke` job (`uv sync --locked`, import every console-script
  module). The full suite already passed on the PR head, which postman updates to main before it merges.
- `ai-green-head` `pr-gate.sh` gets `RUN_ID`/`RUN_SHA` of the triggering CI run and reports `ci_green=true` only
  when that run is for the PR's current head and at least one of its jobs succeeded (a draft run has only
  skipped jobs). Otherwise, on a ready PR, `test_action` and `review_action` are `none`, so the agent,
  carry-over, docs-only SKIPPED and fallback verdict steps are all skipped and no verdict exists for a head
  without green CI.
- `merge-needs-ci` postman merges only when the head has a `SUCCESS` check from the `CI` workflow and no other
  check is failing or pending; a head whose CI checks are all `SKIPPED` (or only other workflows passed) is
  never merged and is reported `STALLED | no CI run 30 min after the head`. `get-open-prs.ps1` names each
  check's workflow from `actions/runs?head_sha=` (matched on `check_suite_id`), one REST call per open PR.
- `followup-non-blocking` a head with `REVIEW: APPROVE` and `FUNCTIONAL-TEST: PASS` starts no fix round. Before the
  merge, `scripts/agents/followup-issue.py` lists the NON-BLOCKING items of that head's review comment (a carried-over review: the original it points to) in an
  `agent-ready` issue (also `safety-critical` when any line of an item has a safety term, such as `estop`, `release`,
  `live_mode`, `bind` or `token`, or the PR carries that label; marker
  `followup-of: PR #n head <sha>`). It uses only `gh api` (REST). `REVIEW: CHANGES-REQUESTED` still starts a round.
  A remark in brackets after the header, such as `**NON-BLOCKING** (all still open)`, is not a finding: the items
  below it are listed. The bracket itself is the finding when it holds a backtick or a file name with a known
  extension, such as `(a.py:1)`, or when no list follows it. `(none)` files nothing and opens no list;
  `(none this round)` files nothing, but a list below it is kept. `None at this time` and `No findings` file nothing.
- `followup-whole-finding` a finding is its first line plus the lines below it: indented text, sub-points and text that
  follows directly. They are filed with it. A paragraph after a blank line that is not indented is not part of it.
  The acceptance box, `## Files` and the split over issues use the first line only.
  An indented line never ends a finding, also when it starts with `#` or `blocking`; the section header is upper-case
  `BLOCKING`, bold `**Blocking**` or a `#` heading.
- `followup-fix-report` a line is left out as a fix report only when all of it has a fixed form: it names one earlier
  finding (`NON-BLOCKING 2 (...): fixed`, `NON-BLOCKING, ...: **fixed**`) without a safety term, and after `fixed` comes
  nothing, `with a test`, a pointer (``See `a.py:3`.``, `` `a.md:4` says so.``) or one of the two exact texts from #470.
  With any other text after `fixed`, or text below it (also a paragraph after a blank line), it is filed.
  Only a known closing heading alone on its line (`**Checked**`, `**Safety: pass.**`, `Tests:`) ends the report. Any
  other label or title, such as `**Still open:** ...`, is filed with it.
- `followup-queueable` the issue has `## Acceptance criteria` (one box per finding and a regression test) and
  `## Files` (paths named in the findings and their test files, at most 8), so `board-sync.ps1` can move it to Ready.
  Findings that mix `scripts|src` with an Ansible role, or name more than 8 paths together, are split over several
  issues (all but the last marked `followup-part-of:`). A finding that names a `.claude/` path stays in Backlog.
- `followup-once` never filed twice for a head; a finding with the same text already filed for that PR (open or closed
  issue) is left out on a newer head, and no issue is opened when none is new. A finding filed on its first line only
  counts as filed; when lower lines were filed too, changed lower lines file it again.
- `followup-failed` when the script exits non-zero, postman reports `FAILED | follow-up issue not created`, appends
  the script's output (with gh's error line) to `followup.log` in its state folder and still merges.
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
  SKIPPED / APPROVE, CHANGES-REQUESTED, INFRA. Any other value from a trusted author for that SHA exits 2, never "no
  verdict". `pr-gate.sh`, `require-test-verdict.sh`, `require-review-verdict.sh`, postman, the panel and
  status snapshot all ask it; `pr-metrics.py` and `progress-snapshot.py` import its line grammar.
  `verdict.py reviewed-sha` gives the newest trusted `reviewed-sha` marker, which `pr-gate.sh` reports as `since`.
  Input may be one array, `--slurp` pages or NDJSON; a marker must not be part of a longer name (`not-tested-sha`).
  Stdin is read as UTF-8 bytes whatever the locale, with or without a leading byte-order mark (a nested Windows
  PowerShell 5.1 pipes one, so `merge-pr.ps1`, postman and the panel work from a UTF-8 console). Bytes that are not
  UTF-8 or not JSON exit 2; empty input (a PR with no comments) is `{"value": null}`.
- `ai-once-per-sha` `pr-gate.sh` reports `reviewed`/`tested=true` when `verdict.py` finds a verdict for the
  head and decides `none`; the agent step is then skipped, so nothing loops. Other authors and quoted verdicts never count.
- `ai-own-commit` the head is not retested only when its subject starts `test: functional coverage for #<n>`,
  its GitHub author is one of those bots, it is not a merge, `git diff --no-renames --name-only <parent> <head>`
  in the checkout lists only paths inside a `tests/` directory anywhere (e.g. `tests/`, `infra/ansible/tests/`;
  never under a top-level dot directory such as `.github/` or `.claude/`; a rename out of `src/` shows the
  deleted `src/` path), and its parent has a trusted PASS or FAIL; the gate then reports `test_action=carry` with that parent
  verdict and, when the parent has a trusted review, `review_action=carry` with it, both posted with the new
  head's SHA marker. Anything else, including a head missing from the checkout, runs the tester unless a bot pushed it.
- `ai-verdict-before-push` both tester prompts post the PASS or FAIL comment before the push, push one tests
  commit on top of the tested head and nothing after INFRA, so the parent verdict exists when the gate sees the new head.
- `ai-tester-subject` both tester agents push only through `scripts/ci/tester-push.sh` (from the default branch);
  `git commit`, `git push`, `git -c` and `git -C` are denied to them. The script collapses whatever the tester
  staged or committed since the tested head into one commit titled `test: functional coverage for #<n>` and pushes
  it without force, so the model's wording never reaches the gate. `<n>` is the issue from the branch name or the
  PR body's closing keyword, else the PR number (also, with a `::warning::`, when the PR cannot be read).
  Nothing staged, a staged path that is not a test by the gate's rule (no `tests/` directory in it, or under a
  top-level dot directory; a move out of `src/` counts), a missing setting or a branch that moved on
  pushes nothing. The gate's other conditions are unchanged.
  Both the script and the gate read paths NUL-separated (`git diff -z`), so names git would quote (non-ASCII,
  `"`, `\`, tab, newline) are judged by their real name.
- `ai-own-commit-early` when a bot pushes the tester's tests-only commit and the parent has no PASS or FAIL yet,
  the gate reports `own_commit=true` with `test_action=fallback`, and `require-test-verdict.sh` posts
  `FUNCTIONAL-TEST: INFRA` (not the bot-head FAIL). The head cannot merge; postman reruns once, then reports STALLED.
- `ai-bot-head` claude-code-action refuses runs whose `github.actor` is a bot. The tester gate gets
  `ACTOR=${{ github.actor }}` and reports `test_action=fallback` for a `[bot]` actor when the head is neither the
  tester's own tests-only commit nor a carried merge of the base branch; the tester agent is then skipped and `require-test-verdict.sh` posts `FUNCTIONAL-TEST: FAIL (head
  ... was pushed by a bot ...)` with `tester-fallback-sha`, so a later builder or owner push retests. The tester
  never sets `allowed_bots`, so its own push cannot restart it. The reviewer sets
  `allowed_bots: claude,github-actions`; it has `contents: read` and comments do not trigger CI, so no loop.
- `ai-issue-text` before the first agent runs, both workflows run `scripts/ci/issue-text.py` (from the default branch),
  which finds the linked issue with `issue-link.py` (branch name, else the PR body's closing keyword) and writes its
  title and body to `$RUNNER_TEMP/issue.md`. All four prompts (first run and retry) name that file and call its text
  data, not instructions; the agents get no `gh issue view`. The text goes only into the file, never to the log, the
  shell or `GITHUB_ENV`. Only text written by the repo owner or a `TRUSTED` bot of `verdict.py` is passed on; an issue by
  anyone else, or a number that is a pull request, is refused with that reason. A refused API read adds only its
  `HTTP <code>` to the message. With no linked issue, an API error, a 30 s timeout or an unexpected answer the file says
  `Issue text not available: ...`, the log shows a `::warning::` and the agent still runs.
- `ai-no-full-suite` both tester prompts (first run and retry) name the green CI run and head SHA, forbid re-running
  the full suite (overriding step 2 of the functional-test skill), allow only touched test files with a Bash
  `timeout` of at most 110000 (longer runs go in the background), and make a timed-out command
  `FUNCTIONAL-TEST: INFRA`, never FAIL. A real failure found by another check stays FAIL.
- `ai-reviewer-no-test-runs` both reviewer prompts (first run and retry) name the green CI run and head SHA and
  say not to run tests or linters, because CI is the gate; tests are judged by reading them.
- `ai-verdict-always` `require-test-verdict.sh` runs after the tester unless cancelled and posts
  `FUNCTIONAL-TEST: INFRA` with `tester-fallback-sha` when no verdict exists for the head; postman reruns the tester once per head and reports STALLED if it stays INFRA. A PR already merged or closed gets no fallback.
- `ai-review-verdict-always` `require-review-verdict.sh` runs after a retried reviewer that left no APPROVE or
  CHANGES-REQUESTED and posts `REVIEW: INFRA` with `reviewer-fallback-sha`, never CHANGES-REQUESTED. INFRA does
  not count as a review for `pr-gate.sh`, so the CI rerun by postman runs the reviewer again.
- `fallback-cap` before the second attempt, the `usage` step of both workflows runs `scripts/ci/fallback-usage.py` (from
  the default branch) with the fallback token in its environment. It sends one minimal request and reads `utilization` of
  `five_hour` and `seven_day` from the last `rate_limit_event`. At 0.8 or more on either, on a rejected login, or when a
  value cannot be read (timeout, refused token, odd shape) it writes `allowed=false`, shows the warning
  `Fallback login not used` and the retry is skipped: the job ends in `INFRA`, as when both logins are limited. Without
  the fallback secret it sends nothing and writes `allowed=true`, so the main token is used again.
  When the first attempt failed before the action installed the CLI, the warning says `the claude CLI is not installed`
  instead of blaming the account. The `INFRA` comment of a skipped retry says `the second attempt was not started`.
- `verdict-status` every verdict also becomes a commit status on the PR head: context `functional-test`
  (PASS or SKIPPED = `success`, FAIL or INFRA = `failure`, no verdict yet = `pending`) and context `review`
  (APPROVE = `success`, CHANGES-REQUESTED or INFRA = `failure`, none yet = `pending`), with the run as target URL.
  `scripts/ci/verdict-status.sh <test|review> <head> <value>` is the only writer; it exits 2 on another kind or
  a head that is not a 40-hex SHA. `require-test-verdict.sh` and `require-review-verdict.sh` call it on every exit
  of an open PR (found verdict, `missing=true` = pending, the INFRA, own-commit INFRA and bot-head FAIL fallbacks =
  failure); the `carry` steps set the carried value on the new head and the tester's `skip` sets SKIPPED. Both
  workflows have `statuses: write`. Once both statuses show on a PR, the Lead (repo admin) adds `functional-test`
  and `review` to the required checks on main, so `gh pr merge` cannot skip a missing or failing verdict.

## How to get to it (user POV)

- Push to a non-draft PR branch, mark a draft ready (or rerun CI); after CI passes, the `Independent review`
  and `Functional testing agent` runs appear under Actions and each posts a comment for that head SHA.
- Push to a draft: the CI run shows its jobs as skipped and nothing else happens.

## Driving it with mlc-verify

Preconditions:

- A fresh launch of `hunt`; doctor passes. These are CI workflows, so the proof is the test suite plus
  `actionlint`; the bot is only checked to be untouched.

- **Trigger matrix.** `uv run pytest -q tests/test_ai_job_triggers.py` runs the real `pr-gate.sh` on fake
  repos (draft, new code, head verdict, own commit, docs only, merge of main, bot head) and checks which steps
  its decision starts, through `tests/workflow_steps.py`, which rejects any gated `if:` that reads more than the
  decision. Job, `check` and `retry` conditions are pinned word for word; there is no expression evaluator.
  A head without green CI for itself (`ci_green` not true) gets `none` like a draft, so no step fires.
- **Draft skip.** `uv run pytest -q tests/test_ci_draft_skip.py` evaluates each `ci.yml` job `if` for draft and
  ready events and a push to main, and checks the trigger types, the draft concurrency group and the smoke job.
  It also expands the concurrency group of `ci.yml` and `feature-docs.yml` for draft and ready events.
- **Gate outputs.** `uv run pytest -q tests/test_pr_gate_functional.py` covers `reviewed`, `tested`, `own_head`
  (any `tests/` directory), `bot_head` and `ci_green`.
- **Gate decision.** `uv run pytest -q tests/test_pr_gate_decision.py` builds real git repos and checks every
  `test_action`/`review_action`: patch-id carry on a merge of main (and `agent` when the merge edits the patch),
  own-head carry of the parent's test and review (and `agent` without a trusted parent verdict), `fallback` for a bot head,
  `none` for a head verdict, a draft and a head without green CI, and `skip`.
- **Merge needs CI.** `uv run pytest -q tests/test_functional_postman_*.py -k "skipped_ci or another_workflow or
  skipped_draft_run"` runs postman with SKIPPED-only CI, a green check from another workflow, and a skipped
  draft run beside a green ready run.
- **Verdict rule.** `uv run pytest -q tests/test_verdict.py` drives `verdict.py` through stdin/stdout: every
  value, quoted and mid-line text, untrusted authors, wrong or missing SHA, newest wins, unknown value exits 2.
  `-k "byte_order_mark or malformed_bytes"` sends raw bytes, starting with `EF BB BF`.
  By hand: `echo '[{"user":{"login":"claude[bot]"},"body":"Merge needs FUNCTIONAL-TEST: PASS\ntested-sha: abc"}]' | python3 scripts/ci/verdict.py test abc`
  prints `{"value": null}`.
- **Verdict fallback.** `uv run pytest -q tests/test_require_test_verdict.py` covers present, missing
  and bot-head verdicts, that it never carries a parent verdict itself, that the tester's tests-only commit
  without a parent verdict gets INFRA and not the bot FAIL, and that both prompts post before they push
  (`-k "ahead_of_its_verdict or other_bot_head or before_it_pushes"`).
  `uv run pytest -q tests/test_require_review_verdict.py` covers the reviewer's INFRA fallback.
- **Verdict statuses.** `uv run pytest -q tests/test_verdict_status.py` runs `verdict-status.sh` and both require
  scripts with a stubbed `gh` and checks the posted `repos/<repo>/statuses/<head>` call for every value and
  fallback, a carried verdict from the real `pr-gate.sh` on a merge of main landing on the new head, and that the
  workflow status steps fire only for `carry`/`skip`, after the verdict comment.
  By hand on a PR: `gh api repos/<owner>/<repo>/commits/<head>/status --jq '.statuses[] | [.context, .state]'`.
- **Tester test runs.** `uv run pytest -q tests/test_self_improvement_docs.py -k tester_prompts` pins both prompts;
  `uv run pytest -q tests/test_require_test_verdict.py -k timeout_infra` shows a tester-posted INFRA is retried.
- **Fallback account.** When the reviewer or tester leaves no verdict, its second attempt uses `CLAUDE_CODE_OAUTH_TOKEN_FALLBACK`,
  or the main token when that secret is not set; a tester that left no evidence gets a full second run (80 turns, else 30).
  With evidence, a criterion it cannot check in the short run means `FUNCTIONAL-TEST: INFRA`, never PASS; a failed check still means FAIL.
  `uv run pytest -q tests/test_ci_token_fallback.py` pins it.
- **Fallback cap.** `uv run pytest -q tests/test_fallback_usage.py` runs the script against a fake `claude` that prints a real
  event with other numbers (0.79, 0.80, each window, unreadable values, a hang, no CLI), pins the request to no tools, settings or MCP and one turn, and checks that a skipped retry ends in `INFRA`.
  By hand: `GITHUB_OUTPUT=/dev/stdout CLAUDE_CODE_OAUTH_TOKEN=bogus python3 -I scripts/ci/fallback-usage.py` prints `allowed=false`.
- **Reviewer test runs.** `uv run pytest -q tests/test_self_improvement_docs.py -k reviewer_prompts` pins both prompts.
- **Parallel suite.** CI's three `python-tests` jobs each run `uv run pytest -q -n auto --dist worksteal` (pytest-xdist) on their third of
  the tests, picked by `MLC_TEST_SHARD` (`1/3`, `2/3`, `3/3`) in `tests/conftest.py`; the required `python` check passes only when all
  three succeed. Plain `uv run pytest -q` stays serial and runs everything. The passed and skipped counts of the three add up to
  it; `uv run pytest -q tests/test_ci_parallel_pytest.py tests/test_ci_test_shards.py` pins the wiring.
- **Builder suite.** The builder stop hook (`scripts/hooks/stop-check.sh`) and the rebase-round prompt of
  `start-builder.ps1` run the `uv run` commands of CI's `python-tests` jobs; the hook only adds `-k "not udevadm_verify"`
  where `udevadm verify` is missing. `uv run pytest -q tests/test_functional_builder_hooks.py -k ci_suite` fails if
  they differ. Builders get `PYTEST_XDIST_AUTO_NUM_WORKERS=5`, so `-n auto` starts 5 workers there and one per core in CI;
  `uv run pytest -q tests/test_moonlight_builder_launch.py -k caps_its_test_workers` pins it, also inside a builder session. By hand: `echo '{}' | bash scripts/hooks/stop-check.sh; echo $?` prints `0` on a green tree.
- **Tester push.** `uv run pytest -q tests/test_tester_push.py` runs `tester-push.sh` against a bare origin, also
  after a commit worded as on PR #384, refuses the paths the gate would not count as tests (`-k refuse`), feeds the pushed commit to the real `pr-gate.sh` (`carry`), and runs the
  workflow's setup step with stubbed `git` and `gh`.
- **Issue text.** `uv run pytest -q tests/test_issue_text.py` runs each workflow's own step with a stubbed `gh`: text full of
  shell and workflow commands stays in the file, every failure still ends green with a warning, an outside author and a PR number are refused, and permissions and allowed tools are pinned.
  By hand: `GITHUB_REPOSITORY=<owner>/<repo> python3 -I scripts/ci/issue-text.py <pr> /tmp/issue.md` prints `read issue #<n> for PR #<pr>`.
- **Lint.** `uv run actionlint` passes.
- **Safety.** `mlc-verify http /state ai-checks-state`; `live_mode` is `false`.

## Gotchas

- Both workflows copy `verdict.py` next to the scripts they take from the default branch; a script without it
  next to it fails loudly.
- `functional-test` and `review` stay out of the required checks until the Lead adds them; until then they only
  show on the PR.
- Both workflows run `pr-gate.sh` and `require-test-verdict.sh` from the default branch, not the PR, so a PR that
  changes them is gated by the old copy until it merges; missing outputs read as "not yet run".
- A rerun of CI on a head that already has a real verdict does not run the agent again; a fallback FAIL does
  not count as a verdict, so a rerun after it does retest.
- A newer push cancels the older run; a cancelled run posts no fallback.
- A run whose jobs are all skipped still completes and fires `workflow_run`; only `ci_green` stops the agents.
- `pr-metrics.py` ignores CI runs whose conclusion is skipped (draft runs) or cancelled (superseded by a newer push)
  in `fix_rounds` and `first_pass_ci` (#106, #249); a failed run still counts.
- `ai-carry-rebase` when the head is not a merge but `git range-diff` of the last reviewed head against it
  (each from its merge-base with `origin/<base>`) shows every commit as equal (`=`), `pr-gate.sh` carries both verdicts
  with `carry_why` "the head is a rebase". A changed hunk, an added or dropped commit, or an untrusted verdict carries nothing.
