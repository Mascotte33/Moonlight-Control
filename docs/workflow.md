# Agent workflow

How an issue becomes merged code, who does each step, and what can go wrong.

## Flow
| Step | Who | Where | Done when |
| --- | --- | --- | --- |
| Plan the phase into issues | Lead | Windows Task Scheduler, or the owner's Claude app chat | Issue has goal, acceptance criteria, risks, `## Files`, labels |
| Ready check | Dispatcher (`dispatch.ps1`, no model) | Task Scheduler via postman | Issue without criteria, a test or `## Files` goes back to Backlog |
| Build | Builder (Sonnet; Opus on `safety-critical`) | WSL Ubuntu-24.04, own worktree, deny-list settings | Draft PR with brief, tests, verify evidence, self-review, marked ready |
| CI | GitHub Actions | VM `mlc-ci` runners (`CI_RUNNER`) | Lint, tests, ansible jobs green on the head |
| Functional test | functional-tester | Actions after green CI | `FUNCTIONAL-TEST` verdict comment |
| Review | reviewer (the other model) | Actions after green CI | `REVIEW` verdict comment |
| Fix rounds | Postman restarts builder | WSL | Round 1 fixes findings, round 2 tries another way, round 3 rebases |
| Merge | Postman | Task Scheduler | CI, tester and reviewer pass; `needs-human` waits for the owner |
| Retro | retro-writer | Lead's subagent | One lesson and one prevention per PR with findings |

`.claude/` changes never come from builders: the Lead batches them into one `needs-human` PR.
Agent tooling fixes the Lead pushes straight to main get a row in `direct-changes.jsonl` on `agent-data`.

## Where things run
- Ubuntu-22.04 (default WSL distro) is the game cluster: nothing from this project, every call names `-d Ubuntu-24.04`.
- Builders: WSL Ubuntu-24.04 as root, clone `~/moonlight-control`, worktrees `~/mlc-builder-<n>`, logs `~/mlc-builder-<n>.log`.
- CI and docker labs: VMware VM `mlc-ci`, three runners with `Restart=always`.
- Panel: `open-panel.ps1` serves on 127.0.0.1:8765; online panel is the status artifact.

## Risks
| Risk | Effect | Guard |
| --- | --- | --- |
| Builder merges, approves or force-pushes over others | Unreviewed code on main | Deny-list in `builder-settings.json`, test `test_builder_settings_deny.py` |
| Builder edits its own rules | Safety rules weakened | `.claude/**` denied; changes only via `needs-human` PR |
| A wsl call without a distro | MLC lands in the game cluster | `test_wsl_distro_pinned.py` for scripts and agent docs |
| Prompt text breaks shell quoting | Builder never starts, no log | `test_builder_prompts_quote_safe.py`; postman `STALLED` after no log |
| Runners die or queue | PRs wait silently | Runners restart always; queued over 2 min means check runners |
| Tests skipped where tools are missing | Broken harness unseen | pwsh installed on `mlc-ci` (snap) so pwsh tests run in CI; VM setup is still by hand |
| AI job ends without a verdict | PR stalls | Postman reruns once, then Needs you |
| Usage limit mid-run | Half-done round | Postman pauses all and resumes after reset |
| Conflicts between parallel PRs | Red stale branches | Round 3 rebase; dispatcher runs 2 builders at a time |
| Live mode turned on by automation | Real game input | `live_mode` false in every automated run; only the owner sets it |
