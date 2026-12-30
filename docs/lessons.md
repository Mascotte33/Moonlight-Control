# Lessons

Read this file at the start of every session, before planning. Newest first.
Each lesson comes from a retro and names the check that now prevents it.

Format:
```
## YYYY-MM-DD — <short title> (PR #n)
- What happened: <one line>
- Root cause: <one line>
- Prevention: <rule added to CLAUDE.md | check added to skill X | test added>
```

## 2026-12-30 — A lesson was recorded without its prevention (PR #310)
- What happened: the lesson for #308 applied no prevention: the deploy feature map still missed two outcomes and stayed stale. The reviewer raised it as BLOCKING.
- Root cause: writing the lesson was treated as the fix; nothing checked that the prevention it named existed.
- Prevention: test: tests/test_deploy_feature_map.py pins the missing deploy outcomes; tests/test_check_feature_docs.py covers the general feature-doc check from #323. test_recorded_lessons_name_a_check now requires an existing test file, a skill step, a rule added or proposed, or "open for the auditor" in every lesson.

## 2026-12-30 — Compose check missed two forms of a flag and a password (PR #332)
- What happened: the compose check missed the admin flag when `command` was one string instead of a list, and missed a password inside a URL (`http://user:password@host`), because it only matched `password=` and `token:` style keys. This repeats #159 and #230.
- Root cause: each check was written for the form in front of the builder, not for every form the value can take.
- Prevention: tests: tests/test_functional_observability_compose_313.py::test_check_fails_on_admin_flag_in_string_form_command and test_check_fails_on_literal_password_in_a_url.

## 2026-12-30 — Feature map said ok while the feature was changed (PR #355)
- What happened: the feature doc was not updated with the change, a repeat of #308. The Telegram part of the finding is obsolete since #419 removed Telegram.
- Root cause: no check ties a changed user-facing variable to its feature doc.
- Prevention: open for the auditor. A test that every *_FILE variable appears in a feature doc would fail today on MLC_STATE_FILE, so none was added here.

## 2026-12-30 — Direct key reads on parsed input had no missing-key test (PRs #334, #353)
- What happened: scripts read required keys directly, so a missing key raised a KeyError or silently dropped a canary worker. The pending missing-key item from #262 was never done.
- Root cause: the functional-test skill asked for a bad-row test, not one per key read.
- Prevention: skill step 5d now requires a missing-key test per direct key read. Test: tests/test_functional_canary_check_352.py::test_scrape_list_without_a_usable_canary_worker_fails_before_the_bot (PR #353). The #334 KeyError path was later removed in #419.

## 2026-12-30 — A resolved alert was sent as FIRING (PR #334)
- What happened: the functional tester failed the Alertmanager Telegram route twice because a resolved alert of a host was reported as FIRING.
- Root cause: the template looped over `.Alerts` instead of `.Alerts.Firing` and `.Alerts.Resolved`.
- Prevention: test: tests/test_functional_observability_hub_webhook.py::test_resolving_one_alert_of_a_host_never_reports_it_as_firing. The Telegram route was removed in #419; this test covers its successor, the hub webhook.

## 2026-12-30 — Fixtures were written from the builder's shape, not real producer output (PRs #337, #339, #344)
- What happened: test samples matched what the builder expected, not what the real writer emits, so a reader could pass its test and fail on real data. #344 also failed later rounds: a `credentials_file` that was not mounted, no Alertmanager wiring, and a verify driver without a required variable.
- Root cause: fixtures came from memory of the format, and the config was not checked against the container that reads it.
- Prevention: skill step 5e now requires verbatim samples from a real run or the producer source. Tests: tests/test_functional_issue326_followup.py (#339), tests/test_token_export.py (#337), and for #344 tests/test_functional_observability_rules_315.py::test_every_file_prometheus_yml_reads_exists_in_the_compose_container and test_compose_prometheus_sends_alerts_to_the_compose_alertmanager.

## 2026-12-30 — CI gate tested with a substring trigger and local refs (PRs #338, #340)
- What happened: the feature-docs workflow test checked the text "labeled, unlabeled", which passes for any text containing it, and the rebase gate relied on local refs that a force push can change.
- Root cause: tests checked text, not the parsed workflow, and assumed the local ref was current.
- Prevention: test: tests/test_check_feature_docs.py now parses the workflow YAML and requires the labeled and unlabeled trigger types (#338). Test: tests/test_pr_gate_rebase.py::test_rebase_force_pushed_over_old_head_is_fetched_from_origin (#340).

## 2026-12-30 — One hung or bad item hid the others in a loop (PRs #364, #384)
- What happened: one item that hung or raised stopped the loop, so the items after it were never reported.
- Root cause: the loop had no per-item guard and the blocking read had no deadline.
- Prevention: test: tests/test_functional_heartbeat_queue_383.py::test_heartbeat_fires_when_the_queue_read_hangs. Skill steps 5h and 5s already require a hung-call and last-item case.

## 2026-12-30 — Phone status words and pictures were not tested per state (PRs #382, #408, #441, #450)
- What happened: the phone list showed a bright picture or a status word for a worker that was not running, and no test covered each state the data could take.
- Root cause: tests checked one state, not every state the word or picture can show.
- Prevention: skill step 5t now requires one test per state and that the word matches it. Test: tests/e2e/test_functional_phone_list_393.py::test_a_new_picture_of_a_worker_that_is_not_running_is_never_bright.

## 2026-12-30 — Redirect leaked the hub secret on 301, 302, 303, 307 and 308 (PR #419)
- What happened: a redirect to another host carried the secret, a repeat of #159.
- Root cause: the sender followed redirects with its headers.
- Prevention: test: tests/test_functional_phone_only_360.py parametrizes the redirect codes 301, 302, 303, 307 and 308 and checks the secret is never sent.

## 2026-12-30 — PowerShell `[datetime]` cast compared instants as local time (PR #422)
- What happened: `[datetime]` turned a `Z` time into local time, so in the repeated autumn hour in Warsaw a newer cancelled run was dropped and the merge gate read green.
- Root cause: the script cast with `[datetime]`, whose compare ignores the offset.
- Prevention: scripts/agents/ci-colour.ps1 casts both sides with `[datetimeoffset]`. Test: tests/test_functional_ci_colour_string_times.py::test_string_start_times_are_compared_as_instants. Skill step 5f now requires `[datetimeoffset]` and says `[datetime]` is not enough.

## 2026-12-30 — Assertions checked only a non-zero exit or a FAIL word (PRs #445, #470)
- What happened: tests proved that something failed, not which check failed. In #470 the refusal tests passed only because the port was already taken, not because the guard refused.
- Root cause: the assertions did not name the cause, so any other failure satisfied them.
- Prevention: skill step 5u now requires the specific check or reason. #445: tests/test_conformance_snapshot_ts.py and tests/test_functional_conformance_bot_clock_413.py assert the exact clock reason. #470: servers get port 0, and tests/test_functional_own_port_refusals_456.py proves each refusal test catches a guard that carries on.

## 2026-12-30 — PowerShell limit parameter accepted 0 and -1 (PR #446)
- What happened: a PowerShell refresh limit accepted 0 and -1, a repeat of the numeric-input case in 5q.
- Root cause: the numeric gate was not tested for every bad value.
- Prevention: test: tests/test_panel_refresh_limit_functional.py parametrizes nan, inf, 0, -1, 0.4 and 86401 and checks the server stops before it serves.

## 2026-12-30 — CI and AI-run states were not all handled (PRs #451, #465)
- What happened: AI jobs on an old commit could be rerun (#465); the cancelled-run gate and a time claim in #451 were not proven at first review.
- Root cause: state handling was tested for the common case only.
- Prevention: tests: tests/test_escalation_policy.py::test_running_ai_jobs_on_an_old_commit_are_never_rerun (#465) and tests/test_ci_test_shards.py::test_required_python_check_passes_only_when_every_shard_succeeded, which runs the gate for `cancelled` (#451). The measured times are in the #451 description.

## 2026-12-30 — INFRA result could hide a FAIL from the tester (PR #453)
- What happened: the functional tester could report INFRA where a real FAIL existed, so the FAIL was hidden. It was fixed in the same PR.
- Root cause: the tester prompt did not say that INFRA never overrides a FAIL.
- Prevention: test: tests/test_ci_token_fallback.py::test_tester_with_partial_evidence_never_passes_an_unchecked_criterion.

## 2026-12-30 — Fault-simulation report missing when the agent call timed out (PR #348)
- What happened: the first functional test of the fault simulation (issue #318) was a FAIL. The report was not always written: a 504 or a urllib timeout from the agent escaped as an unhandled error.
- Root cause: the report writer did not cover the agent-call failure path, so the error ended the run before the report was written.
- Prevention: tests: tests/test_functional_fault_sim_318.py::test_an_agent_timeout_on_a_fault_command_still_writes_the_report and test_an_agent_that_never_gives_a_usable_reply_still_writes_the_report.

## 2026-12-30 — Needs-retro set only by screenshots posted as evidence (PR #428)
- What happened: the row had needs_retro true with fix_rounds 0, blocking 0, functional_fail 0. The only trigger was one human comment (2026-12-29T14:12:45Z) posting 375x812 screenshots as evidence, not a correction. The functional tester's final verdict was PASS and the reviewer raised no BLOCKING finding.
- Root cause: the needs_retro rule counts any human comment, including evidence.
- Prevention: open for the auditor: decide whether evidence-only comments should count in scripts/ci/pr-metrics.py. No defect was found.

## 2026-12-30 — Reviewer found three gaps in the task status labels (PR #443)
- What happened: the independent reviewer found that the branch match was too strict and missed suffixed branches (claude/issue-6-fix), that in-progress and blocked labels could be swapped without a failure, and that labels were read only from the first 100 issues.
- Root cause: the label test covered one label, one branch name and one page.
- Prevention: tests: tests/test_functional_panel_task_state_443.py::test_blocked_wins_closed_wins_and_only_the_exact_branch_counts, test_suffixed_branch_counts_without_matching_another_number and test_labels_of_a_task_missing_from_the_open_page_reach_the_page.

## 2026-12-19 — Deploy check relaxed for no_bot, but the feature map still said status: ok (PR #308)
- What happened: The reviewer approved, but the functional tester FAILed the "CLAUDE.md feature map" criterion: `verify/features/deploy.md` was not updated. `deploy-check` still said every host must report `status: ok`, and `deploy-stop-on-failure` did not describe the new "rollback exited N, so the new release stays installed" outcome. The code and tests were correct; the fix was documentation only (applied in this PR).
- Root cause: The reviewer treated the missing feature-map update as non-blocking, and the builder did not honour its existing "Feature map updated" checklist item for each user-facing string or rule it changed. Nothing in CI reads the feature map against the code, so the gap only showed at the functional test.
- Prevention: test added: tests/test_deploy_feature_map.py pins the `no_bot` and `rollback exited N, so the new release stays installed` outcomes in verify/features/deploy.md. The general CI check for any user-facing diff without a feature-map change is tracked in #323.

## 2026-12-11 — Live-mode guard checked only the next host, and agent ref skipped the role's sha rule (PR #291)
- What happened: The reviewer approved, but the functional tester FAILed two criteria: a host that turned live after the canary was deployed did not stop the rollout, and `mlc-deploy agent main` was accepted and rolled the canary down one release. One fix round added both guards and tests.
- Root cause: The builder read "refuse while any host is live" as the host about to be deployed, and checked the ref in the CLI with a looser rule than the `agent_service` guard. No test put the failure on a host other than the first, and no test compared the CLI ref rule with the role's guard.
- Prevention: check added to skill functional-test (step 5s: "any"/"every" criteria put the failing case on the last item and check that the guard reads every item before each action); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_any_item_in_a_set. The ref-parity case is covered by the existing step 5p; no new test yet, open for the auditor.

## 2026-12-11 — Numeric timeout and multi-group host vars slipped past the builder's tests (PR #284)
- What happened: The functional tester failed two criteria on the wake role. A host in two inventory groups took the other group's `wol_mac` and `ansible_host`, and `mlc-power wake --timeout nan` never exited. Two fix rounds were needed.
- Root cause: The builder's tests never passed a non-finite number to a wait loop, and `nan <= 0` is always false, so the hang went unseen.
- Prevention: check added to skill functional-test (step 5q: numeric inputs that gate a wait are tested with `nan`, `inf`, `0` and a negative value before any side effect); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_numeric_inputs_and_retry_state. The multi-group precedence case has no step yet; open for the auditor.

## 2026-12-11 — Rollback wrote `previous` before the relink, so a failed relink blocked every retry (PR #286)
- What happened: The bot_release rollback recorded the current sha in `previous` before the symlink swap. A failed relink left the link on the old release while `previous` already named it, so every retry was refused and the bot stayed stopped. A fix round moved the write after the relink.
- Root cause: A state marker was written before the step it describes, and no test failed a step midway and then retried.
- Prevention: check added to skill functional-test (step 5r: a state marker is written only after its step succeeds, with a failure-then-retry test); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_numeric_inputs_and_retry_state.

## 2026-12-11 — Close-out gate read issue fields directly, so one stray item hid every phase (PR #262)
- What happened: The new milestone-less-issue gate in `phase-close.py` read `state` and `created_at` with `[]`. The functional tester fed one issue without those keys, the script exited 1, and no close-out opened for any phase. A fix round switched the reads to `.get` and logged which issues hold a phase.
- Root cause: The builder's tests covered only well-formed issue items. The step 5d malformed-item case was not run before the first push, so the direct reads went out untested.
- Prevention: test added (tests/test_functional_phase_close_strays_254.py: test_stray_issue_without_state_does_not_hide_the_other_rows and test_stray_issue_without_created_at_does_not_hide_the_other_rows, merged with #262). Pending: a skill step in functional-test 5d asking for one missing-key test per direct key read before the first push; `.claude/` was not writable in the retro session, so the auditor or a human applies it. Sibling still open: `is_done` in the same script reads `item["state"]` directly.

## 2026-12-10 — Parity test checked a fixed key list, so a new key on one side passed (PR #236)
- What happened: The env-parity test compared only six hard-coded `AGENT_KEYS` between launch and respawn. The reviewer showed that a new `MLC_*` key added to `launch` but not to respawn would pass. Fixed in a fix round by comparing every `MLC_*` key from both sides.
- Root cause: A hand-written key list is a second copy of the thing being checked, so it misses exactly the keys that were added later.
- Prevention: check added to skill functional-test (step 5p: parity tests compare the full derived set, never a fixed list); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_parity_and_socket_waits.

## 2026-12-10 — Dashboard e2e asserted rendered state before the WebSocket opened (PR #231)
- What happened: `test_right_token_streams_state_over_the_websocket` checked `#bot-status` and `#updated`, which the HTTP `/state` reply already fills, so it could pass before the socket existed. It failed in CI on the merge with main. The fix waits on `expect_websocket`, and the builder confirmed the old test fails when `stream()` is delayed. The same PR also needed a fix to a random-octet subnet flake that main already had (octet 77 collided with a template placeholder).
- Root cause: The test waited on a side effect that a different request could produce, not on the event it claimed to test.
- Prevention: check added to skill functional-test (step 5o: wait on the stream event before asserting streamed state); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_parity_and_socket_waits.

## 2026-12-10 — Percent-encoded token with lowercase hex leaked into the log (PR #230)
- What happened: The tester FAILed the alert sender because `_redact` only matched the uppercase output of `quote`. A server that echoed `%3a` put the whole Telegram token into the log. The fix round made redaction match both hex cases. The regression test `test_lowercase_hex_encoded_real_format_token_is_redacted` covered it until #419.
- Root cause: Step 5m asked for "percent-encoded form" without naming the hex case, so the tests checked only the form that `quote` produces.
- Prevention: the test added then was removed with the Telegram sender in #419; check added to skill functional-test (step 5m now requires both hex cases); pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_parity_and_socket_waits.

## 2026-12-10 — Rebase onto main silently broke two E-STOP test premises (PR #233)
- What happened: After the rebase onto main, the stream-down E-STOP test still closed the WS and expected a stale board, but main now retries `/state` on WS close, so the board stayed live. The "no controls" check also forbade the new E-STOP buttons. Both were fixed in a fix round (3b52a6d) after the rebased head had already been reviewed.
- Root cause: The tests set up the state by assuming old behaviour that main had changed. Nothing re-checked that the setup still reached the state the test claimed to prove.
- Prevention: check added to skill functional-test (step 5n: after a rebase onto main, each e2e test asserts its precondition before the action, re-run on the new head; pinned in tests/test_self_improvement_docs.py: test_functional_skill_covers_rebased_test_preconditions).

## 2026-12-10 — Respawned agent env built by hand could drift from the launch env (PR #234)
- What happened: `respawn_agent` in `mlc-verify` rebuilds the agent environment with its own dict, separate from `launch`. The reviewer flagged that a change to the launch env would silently not reach the respawned agent. No test failed, because none compared the two.
- Root cause: Two copies of the same env construction, with no test that they agree.
- Prevention: test added (tests/test_functional_mlc_verify_env_234.py: test_respawned_agent_gets_the_same_env_as_launch). Sharing one env builder is the follow-up refactor; the test catches drift until then.

## 2026-12-09 — New required agent env var missing from the Ansible env file (PR #158)
- What happened: `mlc-agent` now refuses to start without `MLC_TOKEN`, but the Ansible agent env file on main still writes only `MLC_BIND`, so the next worker deploy would crash-loop the agent. The first CI run also failed `test_no_secrets_and_read_only_token` because the nightly HIL token used `secrets.token_urlsafe`, which that test flags. One fix round.
- Root cause: The startup requirement was added in code and tested there, but no check compared it with the deploy template that starts the process.
- Prevention: check added to skill functional-test (step 5l: every new required env var must appear in the deploy template or link an open `safety-critical` issue); a test-level check is a follow-up because it would fail on main today.

## 2026-12-09 — Secret-in-URL sender needed redirect and error-text checks (PR #159)
- What happened: The Telegram sender puts the bot token in the request URL. The reviewer's non-blocking findings were that a percent-encoded token would survive `_redact`, and that urllib follows redirects, so a misconfigured API URL could send the token to another host. The metrics row logged one blocking finding, but the only CHANGES-REQUESTED verdict was the reviewer's no-verdict fallback. The functional test covered only the plain token in logs.
- Root cause: Secret-leak tests checked one literal form of the token, and no test covered redirects for a secret carried in a URL.
- Prevention: check added to skill functional-test (step 5m: secrets in URLs are tested in percent-encoded form in error text and across redirects); the redirect test is a follow-up because it would fail on the current sender.

## 2026-12-09 — Functional tester FAILed an unfinished full-suite run; step-5g test crashed on a moved anchor (PR #150)
- What happened: The tester ran the full suite in the foreground, hit its time limit, and posted FAIL with no result, so the PR needed a fix round to get a verdict. The reviewer also noted that the docs test splits on the step label and raises a bare IndexError if the step is renumbered.
- Root cause: The docs tests read skill steps by splitting on the label with no readable failure, so a moved step looked like a crash rather than a lost rule.
- Prevention: test added (tests/test_self_improvement_docs.py: test_functional_skill_step_anchors_fail_readably, which asserts each pinned step label is present with a message).

## 2026-12-08 — Recovery test released the hung readers first, so a source stuck for good stayed unreadable (PR #209)
- What happened: After 4 hung state reads, the agent never read a restored `state.json` again, so `/health`, `/state` and the alert watcher stayed `unreadable` until restart. The builder's recovery test released the stuck readers before checking recovery, so it passed. The tester's functional test caught it in the fix round.
- Root cause: The recovery test proved recovery only for readers that finish, not for a source that stays stuck, which is the case that matters.
- Prevention: test added (tests/test_functional_agent_estop_197.py: test_replaced_state_file_is_read_again_after_many_hung_reads, stuck readers never released); skill step 5k added to functional-test.

## 2026-12-08 — Offset timestamps compared as text miscounted fix rounds (PR #211)
- What happened: `fix_rounds` compared `created_at` and commit dates as strings, so a commit at `+02:00` before a verdict was counted as a fix round. The tester's functional test failed it on e54cda6. A review finding (untrusted verdicts counted) was fixed in the same round.
- Root cause: The timestamp tests used only `Z` values, so text comparison looked right. This is a repeat of the 2026-12-07 timestamp lesson, whose step 5f did not name offset values.
- Prevention: test added (tests/test_pr_metrics.py: test_commit_dates_with_an_offset_are_compared_as_instants, fails on the text compare); repeat, so skill step 5f now names offset values (`Z` vs `+01:00`) and is pinned in tests/test_self_improvement_docs.py.

## 2026-12-08 — Screenshot capture hang starved the request threads so estop waited (PR #180)
- What happened: The screenshot endpoint was a sync handler; 45 hung captures used up the request threads and `POST /command` (estop) could not get through. The tester's estop test caught it in the fix round.
- Root cause: The endpoint was tested for a capture that fails or returns, never for a capture that hangs while a stop must still get through.
- Prevention: check added to skill functional-test (step 5h); test added in tests/test_agent_screenshot_hang.py (fails on the old code).

## 2026-12-08 — Moonlight builders would drop to Sonnet on firmware and input-path work (PR #184)
- What happened: The model rule read `safety-critical` from the Moonlight repo, where that label does not exist, so every bot issue, including firmware and input-path work, would start on Sonnet. The reviewer blocked it; one fix round.
- Root cause: The label lookup was checked only for the agent repo's own labels, and no test ran the dispatcher against a Moonlight issue with the label missing.
- Prevention: check added to skill functional-test (step 5j), which requires the Moonlight model choice to be tested; test pins it in tests/test_self_improvement_docs.py.

## 2026-12-08 — Review fallback counted as a blocking finding while agents could not run (PR #182)
- What happened: Both the tester and the reviewer ended with no verdict (agent errors, under 1 s, $0), so the PR got a FUNCTIONAL-TEST INFRA and a REVIEW CHANGES-REQUESTED with no real finding. The metrics row counted it as one blocking finding. CI was green and two fix rounds were not needed (the builder made none).
- Root cause: The no-verdict fallback was posted as CHANGES-REQUESTED, so a missing verdict looked like a defect in the metrics and the gate.
- Prevention: check already in place from PR #201 (no-verdict is INFRA with one rerun, tested in tests/test_merge_pr.py); the metrics collector should not count INFRA as a blocking finding, passed to the auditor as a follow-up.

## 2026-12-08 — Agent end-to-end test read state one tick late, so it needed a wait (PR #186)
- What happened: `/state` read right after a command could return the previous tick's snapshot, so the verify reads needed a 0.5 s wait. The PR had one human comment and no blocking finding.
- Root cause: The test assumed the state endpoint was current at the moment the command returned, a timing fact about the bot's tick that the test did not account for.
- Prevention: check added to skill functional-test (step 5i): state reads after a command wait on the stream or a poll with a deadline.

## 2026-12-08 — Reviewer verdict fallback fixture used a marker the real writer never emits (PR #201)
- What happened: The new test built a `REVIEW: INFRA` comment with a `reviewed-sha:` marker, which the real fallback never writes. The reviewer found that `latest_reviewed_sha` would then set `since` to that head, so a rerun would review an empty diff.
- Root cause: The fixture was written by hand to match the parser, not copied from the writer, so the test passed while the production path behaved differently.
- Prevention: check added to skill functional-test (step 5e: fixtures use the exact marker the real writer emits). Test fix (or INFRA skip in `latest_reviewed_sha`) is a follow-up code change, not made here.

## 2026-12-08 — Logs endpoint review passed but the tester FAILed on a bot-pushed head (PR #176)
- What happened: The reviewer found no blocking issue and two non-blocking notes (logs can expose secrets; mocked `os.fdopen` tests). The tester returned FAIL only because the head was pushed by a bot account, so it would not run; the builder had to push again. One fix round.
- Root cause: The push path does not check which account made the commit, so the tester's gate was hit at the end of the run instead of before the PR was opened.
- Prevention: rule proposed for the auditor to fold into CLAUDE.md: builder pushes come from the builder or owner account, and a FAIL caused by the push account is an INFRA re-push, not a product FAIL. No test added yet.

## 2026-12-07 — Control server could leave the bot acting: thread crash, send after pause, restart after estop, Moonlight repo (PR #222)
- What happened: Review found three stop-path holes: a crashed control thread left the loop running with no release, socket or dead-man; the current tick could still press a key after `pause` was acknowledged; the watchdog restart brought a stopped bot back as `running`. Two fix rounds.
- Root cause: Release was tested only for commands that arrive and succeed, never for the control layer dying, a command landing mid-tick, or the process starting again under its supervisor.
- Prevention: check added to skill functional-test (step 5g).

## 2026-12-07 — Stop path tested for Ctrl-C but not SIGTERM; conformance check left the bot running (PR #141)
- What happened: The conformance check passed its own tests, but the functional tester found that SIGTERM left the fake bot `running` with no final pause, and that a malformed `--state-endpoint` raised a traceback. Four fix rounds, plus one human comment; the reviewer's non-blocking notes on timing sleeps and an unreasoned `noqa` were also missed.
- Root cause: The builder tested Ctrl-C (SIGINT) only. Skill step 5c already requires SIGTERM, but nothing in the repo forces it, so a new `signal.signal` handler could land with no SIGTERM test.
- Prevention: test added (tests/test_self_improvement_docs.py: test_every_signal_handler_has_a_sigterm_test) which fails when a module under src/ installs a signal handler and no test that mentions SIGTERM covers it. Repeat of step 5c, now enforced by CI rather than by the tester's memory.

## 2026-12-07 — Timestamp test passed on a local-time zone and failed on UTC runners; the fix landed in a retro branch (PR #139)
- What happened: After #135 merged, CI went red on every branch because tests/test_panel_phase_lead_fallback.py compared `updated_at` with a local-time text string, and the UTC runners failed it. The Lead fixed the line inside the unrelated retro branch (#139) while #143 fixed the same line on main, so #139 needed a merge conflict fix and two fix rounds. The reviewer also noted the unrelated fix and a stale lesson sentence.
- Root cause: The #135 test asserted a text prefix from a time zone, so it passed only where the author's clock was set, and no check ran timestamp tests under another zone. The fix was bundled into a docs PR, which hid it from the one-issue-per-PR rule.
- Prevention: test added (tests/test_self_improvement_docs.py: test_functional_skill_runs_timestamp_tests_under_utc, which pins the new step) and skill step 5f added to functional-test: any test that reads a timestamp compares parsed instants and runs under TZ=UTC and TZ=Europe/Warsaw. Repeat of the one-issue-per-PR rule in CLAUDE.md, now enforced by the tester's step 5f.

## 2026-12-07 — Quality report read only the top of the inbox; malformed rows still aborted it (PR #127)
- What happened: Review found the INFRA and usage count read only `inbox/*.msg`, while the wait script moves delivered messages to `inbox/done/`, so the report printed a false 0. The tester then found that one malformed metrics row (missing `pr`, bad `merged_at`, non-numeric `human_comments`, non-dict `finding_types`) aborted the whole report. Two fix rounds.
- Root cause: The fixture held messages in the top folder only, so it never matched the layout another script produces. The builder did not write the malformed-row case that lesson 2026-12-02 (#123) already requires, so the tester found it again.
- Prevention: test added (tests/test_quality_measures.py: test_inbox_reads_done_folder_and_bad_encoding) and skill step 5e added to functional-test (fixtures must match the layout other scripts write). Repeat of lesson 2026-12-02 (PR #123): step 5d now applies to every parsed row, not only the first one.

## 2026-12-07 — Shorter builder status line broke the panel's activity parse (PR #129)
- What happened: Cutting the `LAST` line to 400 characters made the panel's `ConvertFrom-Json` fail on almost every builder line, so activity showed empty. The first version passed CI and the tester's first run, and the reviewer caught it only from the reader's code.
- Root cause: The change shortened a shared output without checking which script parsed it. The brief's risk list said "none", and the test fixture was a plain text string, not a real stream-json line.
- Prevention: test added (tests/test_quiet_agent_output.py: test_builder_status_keeps_activity_and_shortens_line, fed a realistic stream-json line over 400 characters) and skill step 5e added to functional-test: each reader of a changed output gets a test on a realistic sample.

## 2026-12-07 — Usage-limit pause dropped escalation decisions and ignored a reset already past (PR #132)
- What happened: Review found three blocking defects: a mixed batch threw away the escalation decision (a builder on rung 3 lost its FAILED message and was restarted); a reset time already in the past paused for an extra hour and sent a second PAUSED; a failed `rm` left the pause state saved. Two fix rounds.
- Root cause: The tests covered one exit at a time and always assumed a future reset, so the batch and boundary paths were never run. The reviewer, not the tester, found them.
- Prevention: tests added (tests/test_functional_postman_usage_limit.py: test_mixed_batch_keeps_the_ladder_decision_of_other_exits, test_reset_already_past_restarts_at_once_without_pausing, test_failed_removal_keeps_no_pause_and_tells_once_later) and skill step 5e added to functional-test: a time gate or a batch gets a mixed-batch test and an already-past boundary test.

## 2026-12-02 — Metrics script dropped the whole row on a `gh` error or a token row without `role` (PR #123)
- What happened: Review of the per-agent metrics change found 6 non-blocking defects: a `gh` failure on the linked issue and a `KeyError` on an incomplete token row would each lose the PR's metrics row; `phase-report` had a dead `day` key and crashed on a missing `date`; one file held five functions. Two fix rounds. The tester's FAIL was only the bot-push fallback (head pushed by github-actions), not a defect; it passed on the next commit.
- Root cause: Tests covered the happy path. No test made an external call raise or fed a malformed input row, so the row-level failure mode surfaced only in review.
- Prevention: check added to skill functional-test (step 5d: every external call and every parsed input file gets one test with a raised error and one with a malformed row; the rest of the output must still be produced). Regression tests for #123 landed in 5affa07.

## 2026-11-24 — HIL stop path skips the final release on interrupt; report check accepts `{}` (PR #40)
- What happened: Hardened nightly HIL passed review with 3 findings: `Require smoke report` only checks `test -s`, so `{}` passes; a KeyboardInterrupt during the serial exchange skips the final firmware `X` (pre-existing, not fixed here); static workflow tests cannot show cancel behaviour.
- Root cause: Stop-path tests cover only the normal return, never an interrupt mid-exchange, and the report check was tested for missing or empty files but not for content.
- Prevention: check added to skill functional-test (step 5c); regression test (KeyboardInterrupt on `P` must still send the final `X`, in tests/test_hil_firmware_smoke.py) is tracked in #44 and lands with the fix, because adding it now would turn main red.

## 2026-11-24 — Stop hook ran its checks from the session cwd, not the repo root (PR #22)
- What happened: From a subdirectory the stop hook ran ruff and pytest in that folder, so a green tree blocked the builder; a fix round was needed to add cd to the repo root.
- Root cause: The hook commands assumed the session cwd was the repo root, and no test started the hook from a subdirectory until the reviewer asked for one.
- Prevention: test added (tests/test_functional_builder_hooks.py: test_stop_hook_runs_checks_from_repo_root_when_started_in_subdirectory, which asserts every check runs from the resolved repo root).

## 2026-11-24 — Effort cap changed in code but not in panel label text (PR #21)
- What happened: Functional test FAILED on PR #21 because scripts/agents/panel.html still advertised "Opus high" for the tester; CI went red and a fix round was needed.
- Root cause: The cap was checked only where effort is set (frontmatter, CLI flags), so a user-facing label that describes the same setting was never checked; the label test was added only in the fix round.
- Prevention: test added (tests/test_effort_cap.py: test_panel_labels_do_not_advertise_high_effort, plus --effort=VALUE form now matched by the CLI-flag test).

## 2026-11-24 — Condensing CLAUDE.md dropped the testing gates (PR #23)
- What happened: A "same rules, shorter" CLAUDE.md rewrite lost the gate ordering rule and most gate checks; CI also failed on reworded phrases the doc tests require.
- Root cause: No test pinned the gate checks, and the rewrite was judged by line count and hand review, not by a rule-by-rule diff.
- Prevention: test added (`test_claude_md_keeps_every_testing_gate` in tests/test_self_improvement_docs.py)
## 2026-11-24 — Self-hosted hardware workflow left mutable action tags and a failure-only log upload (PR #36)
- What happened: Review of the nightly HIL workflow on the Arduino runner flagged unpinned actions (`@v4`, `@v6`) and an evidence upload gated on `failure()` only, so a cancelled job (20-minute timeout) or a serial open error lost `hil-smoke.json` and the logs; PR merged after 2 fix rounds.
- Root cause: The workflow tests asserted the literal `if:` string `failure()` and never checked runner trust or the cancelled and early-exit paths; no check looked at `uses:` pins for workflows that run on a machine with hardware access.
- Prevention: check added to skill functional-test (step 5b: on a self-hosted runner every `uses:` must be a full commit SHA, every evidence upload must run on `failure() || cancelled()`, and a missing report is a FAIL). No test added here: `test_failure_uploads_logs_and_agent_is_always_stopped` pins the current `failure()` value, and a stricter test would turn main red before the workflow fix lands.
