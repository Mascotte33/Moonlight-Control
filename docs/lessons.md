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

## 2026-11-24 — HIL stop path skips the final release on interrupt; report check accepts `{}` (PR #40)
- What happened: Hardened nightly HIL passed review with 3 findings: `Require smoke report` only checks `test -s`, so `{}` passes; a KeyboardInterrupt during the serial exchange skips the final firmware `X` (pre-existing, not fixed here); static workflow tests cannot show cancel behaviour.
- Root cause: Stop-path tests cover only the normal return, never an interrupt mid-exchange, and the report check was tested for missing or empty files but not for content.
- Prevention: skill step proposed for functional-test 5c (not applied: .claude/ out of scope this run); test to add with the fix in tests/test_hil_firmware_smoke.py: KeyboardInterrupt on `P` must still send the final `X`. Not added now, it would turn main red before the fix lands.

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
