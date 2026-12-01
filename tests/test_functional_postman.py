import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "scripts" / "agents"
PWSH = shutil.which("pwsh")
GIT = shutil.which("git")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

HEAD_TIME = "2026-11-24T10:00:00Z"
LATER = "2026-11-24T11:00:00Z"


def pr(number=15, head="aaa", checks="SUCCESS", review=None, test=None, branch="claude/issue-13"):
    comments = [
        {"createdAt": LATER, "body": f"{k}: {v}\n<!-- {m}-sha: {head} -->"}
        for k, m, v in (("REVIEW", "reviewed", review), ("FUNCTIONAL-TEST", "tested", test))
        if v
    ]
    return {
        "number": number,
        "headRefName": branch,
        "headRefOid": head,
        "isDraft": False,
        "labels": [],
        "mergeable": "MERGEABLE",
        "statusCheckRollup": [{"name": "python", "workflowName": "CI", "conclusion": checks}],
        "comments": comments,
        "commits": [{"oid": head, "committedDate": HEAD_TIME}],
        "url": f"https://example.test/pull/{number}",
    }


COMMENTS_JQ = (
    "[[.[] | select(.number == $n) | .comments[]? | {body, created_at: .createdAt, "
    'user: (.user // {login: "github-actions[bot]"})}]]'
)


PULLS_JQ = (
    "map({number, title, draft: .isDraft, html_url: .url, "
    "head: {ref: .headRefName, sha: .headRefOid},"
    " labels: [.labels[]? | {name}]})"
)
PULL_JQ = (
    '.[] | select(.number == $n) | {mergeable: (if .mergeable == "MERGEABLE" then true '
    'elif .mergeable == "CONFLICTING" then false else null end)}'
)
COMMITS_JQ = (
    "[[.[] | select(.number == $n) | .commits[] | "
    "{sha: .oid, commit: {committer: {date: .committedDate}}, "
    'author: {login: (.authors[0].login // "")}}]]'
)
RUNS_JQ = (
    "first(.[] | select(.headRefOid == $h)) | {check_runs: [.statusCheckRollup[] | "
    '{name, check_suite: {id: (.workflowName // "none")}, '
    'conclusion: (if (.conclusion // "") == "" then null '
    "else (.conclusion | ascii_downcase) end)}]}"
)
WORKFLOW_RUNS_JQ = (
    "first(.[] | select(.headRefOid == $h)) | {workflow_runs: [.statusCheckRollup[] "
    "| select(.workflowName) | {name: .workflowName, check_suite_id: .workflowName}] | unique}"
)
VIEW_JQ = (
    '{state: (.state | ascii_downcase), merged: (.state == "MERGED"), title, html_url: .url, '
    "head: {ref: .headRefName}}"
)
ISSUES_JQ = (
    "[[.[] | {number, state: (.state | ascii_downcase), created_at: .createdAt, labels, body, "
    "html_url: .url}]]"
)
HELD_JQ = "[[.[] | {number, title, html_url: .url}]]"


@pytest.fixture
def stack(tmp_path):
    bin_dir = tmp_path / "bin"
    scripts = tmp_path / "scripts"
    data = tmp_path / "data"
    state = tmp_path / "state"
    for d in (bin_dir, scripts, data, state):
        d.mkdir()
    agents = (
        "postman",
        "usage",
        "invoke-wsl",
        "wait-inbox",
        "ci-runner-switch",
        "dispatch",
        "update-checkout",
        "verdict",
        "flatten-pages",
        "get-open-prs",
        "board-sync",
        "escalation",
        "ci-colour",
    )
    for name in (f"{a}.ps1" for a in agents):
        shutil.copy(AGENTS / name, scripts / name)
    shutil.copy(AGENTS / "read-exits.sh", scripts / "read-exits.sh")
    (tmp_path / "ci").mkdir()
    shutil.copy(ROOT / "scripts" / "ci" / "verdict.py", tmp_path / "ci" / "verdict.py")
    (scripts / "start-builder.ps1").write_text(
        f'param($Issue, $Round = 0)\nAdd-Content "{data}/started.txt" "$Issue $Round"\n'
        f'if (Test-Path "{data}/restart-crashes") {{ Add-Content "{data}/exits.txt" "$Issue 1" }}\n'
    )
    (scripts / "start-auditor.ps1").write_text(f'Add-Content "{data}/started.txt" "auditor"\n')
    (scripts / "notify-user.ps1").write_text(
        f'param($Title, $Text, $Url)\nAdd-Content "{data}/toasts.txt" "$Title | $Text | $Url"\n'
    )
    (bin_dir / "gh-api").write_text(
        "#!/bin/bash\n"
        'a="$*"\n'
        'n="${a#*/pulls/}"; n="${n%%/*}"; n="${n%%\\?*}"\n'
        'case "$a" in\n'
        f'  *"-X PUT"*"/merge"*) [ -e "{data}/merge-fails" ] && exit 1; '
        f'echo "$n" >> "{data}/merged.txt";;\n'
        f'  *"-X DELETE"*) echo "${{a##*/heads/}}" >> "{data}/deleted.txt";;\n'
        f'  *"-X PUT"*"/update-branch"*) [ -e "{data}/update-fails" ] && exit 1; '
        f'echo "$n" >> "{data}/updated.txt";;\n'
        f'  *"/pulls?state=open"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'jq "$PULLS_JQ" "{data}/prs.json";;\n'
        f'  *"/pulls/"*"/commits"*) jq --argjson n "$n" "$COMMITS_JQ" "{data}/prs.json";;\n'
        f'  *"/pulls/"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'if [ -s "{data}/view.json" ]; then jq "$VIEW_JQ" "{data}/view.json"; '
        f'else jq --argjson n "$n" "$PULL_JQ" "{data}/prs.json"; fi;;\n'
        f'  *"/commits/"*"/check-runs"*) h="${{a#*/commits/}}"; '
        f'jq --arg h "${{h%%/*}}" "$RUNS_JQ" "{data}/prs.json";;\n'
        f'  *"/actions/runs?head_sha="*) h="${{a#*head_sha=}}"; '
        f'jq --arg h "${{h%%&*}}" "$WORKFLOW_RUNS_JQ" "{data}/prs.json";;\n'
        f'  *"/issues/"*"/comments"*) a="$*"; n="${{a#*/issues/}}"; '
        f'jq --argjson n "${{n%%/*}}" "$COMMENTS_JQ" "{data}/prs.json";;\n'
        f'  *"/issues/"[0-9]*) cat "{data}/issue.json";;\n'
        f'  *"/issues?"*"state=all"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'[ -e "{data}/sync-down" ] && exit 1; echo x >> "{data}/issues-polls.txt"; '
        f'jq "$ISSUES_JQ" "{data}/issues-all.json";;\n'
        f'  *"/issues?"*"needs-human"*) [ -e "{data}/gh-down" ] && exit 1; '
        f'jq "$HELD_JQ" "{data}/issues.json";;\n'
        f'  *) cat "{data}/annotations.txt";;\n'
        "esac\n"
    )
    (bin_dir / "gh").write_text(
        "#!/bin/bash\n"
        f'case "$1 $2" in\n'
        f'  "api "*) exec "{bin_dir}/gh-api" "$@";;\n'
        f'  "run list") case "$*" in *--status*) cat "{data}/failed-runs.json";; '
        f'*"--json status"*) cat "{data}/ai-runs.json";; '
        "*) echo '[{\"databaseId\": 7}]';; esac;;\n"
        f'  "run rerun") echo "$3" >> "{data}/rerun.txt";;\n'
        f'  "run view") cat "{data}/run-view.json";;\n'
        f'  "variable get") [ -e "{data}/var.txt" ] && cat "{data}/var.txt" || exit 1;;\n'
        f'  "variable set") [ -e "{data}/var-locked" ] && exit 1; echo "$5" > "{data}/var.txt";;\n'
        f'  "variable delete") rm -f "{data}/var.txt";;\n'
        f'  "project field-list") cat "{data}/fields.json";;\n'
        f'  "project item-add") [ -e "{data}/add-down" ] && exit 1; '
        f'echo "$*" >> "{data}/adds.txt"; echo \'{{"id": "new-item"}}\';;\n'
        f'  "project item-list") case "$*" in *1000*) '
        f'echo x >> "{data}/board-polls.txt";; esac; cat "{data}/board.json";;\n'
        f'  "project item-edit") [ -e "{data}/edit-down" ] && exit 1; '
        f'echo "$*" >> "{data}/edits.txt";;\n'
        f'  "issue edit") ;;\n'
        f'  *) echo "GraphQL-backed gh call: $*" >> "{data}/graphql.txt"; exit 1;;\n'
        "esac\n"
    )
    (bin_dir / "wsl.exe").write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{data}/wsl-args.txt"\n'
        f'[ -e "{data}/wsl-hang" ] && exec sleep 60\n'
        f'[ -e "{data}/wsl-fail" ] && '
        "{ printf 'T\\0h\\0e\\0\\nError\\n'; exit 1; }\n"
        'case "$*" in\n'
        f'  *rate_limit_event*) cat "{data}/usage.txt";;\n'
        f'  *pgrep*) cat "{data}/running.txt";;\n'
        f'  *"rm -f"*) [ -e "{data}/rm-fail" ] && exit 1; '
        f'echo "$*" >> "{data}/removed.txt"; : > "{data}/exits.txt";;\n'
        f'  *.exit*) cat "{data}/exits.txt";;\n'
        "esac\n"
    )
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    for name in ("usage.txt", "running.txt", "exits.txt", "annotations.txt"):
        (data / name).write_text("")
    (data / "prs.json").write_text("[]")
    (data / "issues.json").write_text("[]")
    (data / "ai-runs.json").write_text('[{"status": "in_progress"}]')
    (data / "failed-runs.json").write_text("[]")
    (data / "board.json").write_text('{"items": []}')
    (data / "issues-all.json").write_text("[]")
    names = ("Backlog", "Ready", "In progress", "Review", "Done")
    (data / "fields.json").write_text(
        json.dumps(
            {
                "fields": [
                    {
                        "name": "Status",
                        "id": "FIELD",
                        "options": [{"name": n, "id": "o-" + n.replace(" ", "")} for n in names],
                    }
                ]
            }
        )
    )
    env = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        COMMENTS_JQ=COMMENTS_JQ,
        PULLS_JQ=PULLS_JQ,
        PULL_JQ=PULL_JQ,
        COMMITS_JQ=COMMITS_JQ,
        RUNS_JQ=RUNS_JQ,
        WORKFLOW_RUNS_JQ=WORKFLOW_RUNS_JQ,
        VIEW_JQ=VIEW_JQ,
        ISSUES_JQ=ISSUES_JQ,
        HELD_JQ=HELD_JQ,
    )

    def run(prs=None, code=0, extra=(), **files):
        if prs is not None:
            (data / "prs.json").write_text(json.dumps(prs))
        for name, text in files.items():
            (data / name.replace("_", ".").replace("issues.all", "issues-all")).write_text(text)
        result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
            [
                PWSH,
                "-NoProfile",
                "-File",
                str(scripts / "postman.ps1"),
                "-StateDir",
                str(state),
                *extra,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == code, result.stdout + result.stderr
        return result

    def started():
        f = data / "started.txt"
        return f.read_text().split("\n")[:-1] if f.exists() else []

    def inbox():
        return [p.read_text().strip() for p in sorted((state / "inbox").glob("*.msg"))]

    return run, started, inbox, data, scripts, state, env


def not_stalled(msgs):
    return [m for m in msgs if "| STALLED |" not in m]


def usage(status="allowed", resets_in=3600, week_util=0.4, week_resets_in=5 * 86400):
    now = int(time.time())
    return json.dumps(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": status,
                "resetsAt": now + resets_in,
                "rateLimitType": "five_hour",
                "unifiedWindows": {
                    "seven_day": {"utilization": week_util, "resetsAt": now + week_resets_in}
                },
            },
        }
    )


def test_builder_branch_with_suffix_climbs_the_ladder(stack):
    run, started, inbox, *_ = stack
    run([pr(test="FAIL", branch="claude/issue-29-hooks-followups")])
    assert started() == ["29 1"]
    assert inbox() == []


def test_red_pr_climbs_the_ladder_one_rung_per_new_head(stack):
    run, started, inbox, *_ = stack
    run([pr(head="a1", checks="FAILURE")])
    run([pr(head="a1", checks="FAILURE")])
    assert started() == ["13 1"]
    run([pr(head="a2", review="CHANGES-REQUESTED")])
    assert started() == ["13 1", "13 2"]
    run([pr(head="a3", test="FAIL")])
    assert started() == ["13 1", "13 2"]
    msgs = inbox()
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | issue #13 | FAILED | FUNCTIONAL-TEST: FAIL; rung 3")
    run([pr(head="a4", checks="FAILURE")])
    assert "rung 4" in inbox()[-1]


def test_red_pr_from_lead_branch_goes_to_the_lead_once_per_head(stack):
    run, started, inbox, *_ = stack
    run([pr(number=19, branch="claude/builder-continue", checks="FAILURE")])
    run([pr(number=19, branch="claude/builder-continue", checks="FAILURE")])
    assert started() == []
    assert inbox() == [
        "postman | PR #19 | FAILED | CI red; your branch, fix it yourself | https://example.test/pull/19"
    ]


def test_verdict_older_than_head_is_ignored(stack):
    run, started, *_ = stack
    old = pr(head="b1")
    old["comments"] = [{"createdAt": "2026-11-24T09:00:00Z", "body": "REVIEW: CHANGES-REQUESTED"}]
    run([old])
    assert started() == []


def test_tester_bot_commit_does_not_hide_verdicts(stack):
    run, started, *_ = stack
    p = pr(head="c1", review="CHANGES-REQUESTED", test="PASS")
    p["commits"].append({"committedDate": LATER, "authors": [{"login": "claude[bot]"}]})
    run([p])
    assert started() == ["13 1"]


def test_stalled_pr_without_verdicts_reruns_ci_once_per_head(stack):
    run, started, inbox, data, *_ = stack
    run([pr(head="d1", review="APPROVE")])
    run([pr(head="d1", review="APPROVE")])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert started() == []
    assert [m.split(" | ")[2] for m in inbox()] == ["STALLED"]


def test_infra_verdict_reruns_the_tester_once_then_stalls(stack):
    run, started, inbox, data, _, state, _ = stack
    for _ in range(3):
        run([pr(head="f1", review="APPROVE", test="INFRA")])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert inbox() == []
    db = json.loads((state / "postman.json").read_text())
    db["issues"]["13"]["infraAt"] -= 1801
    (state / "postman.json").write_text(json.dumps(db))
    run([pr(head="f1", review="APPROVE", test="INFRA")])
    run([pr(head="f1", review="APPROVE", test="INFRA")])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert started() == []
    assert inbox() == [
        "postman | PR #15 | STALLED | tester rerun gave no verdict 30 min later"
        " | https://example.test/pull/15"
    ]


def test_infra_state_from_an_older_postman_does_not_stall_at_once(stack):
    run, _, inbox, data, _, state, _ = stack
    run([pr(head="f1", review="APPROVE", test="INFRA")])
    db = json.loads((state / "postman.json").read_text())
    del db["issues"]["13"]["infraAt"]
    (state / "postman.json").write_text(json.dumps(db))
    run([pr(head="f1", review="APPROVE", test="INFRA")])
    run([pr(head="f1", review="APPROVE", test="INFRA")])
    assert inbox() == []
    assert "infraAt" in json.loads((state / "postman.json").read_text())["issues"]["13"]


def test_infra_state_from_an_older_postman_stalls_once_after_the_restarted_clock(stack):
    run, started, inbox, data, _, state, _ = stack
    run([pr(head="f2", review="APPROVE", test="INFRA")])
    db = json.loads((state / "postman.json").read_text())
    del db["issues"]["13"]["infraAt"]
    (state / "postman.json").write_text(json.dumps(db))
    run([pr(head="f2", review="APPROVE", test="INFRA")])
    db = json.loads((state / "postman.json").read_text())
    db["issues"]["13"]["infraAt"] -= 1801
    (state / "postman.json").write_text(json.dumps(db))
    for _ in range(3):
        run([pr(head="f2", review="APPROVE", test="INFRA")])
    assert started() == []
    assert [m.split(" | ")[2] for m in inbox()] == ["STALLED"]
    assert "tester rerun gave no verdict" in inbox()[0]
    assert set((data / "rerun.txt").read_text().split()) == {"7"}


READY_BODY = "## Acceptance criteria\n- x works, a test covers it\n\n## Files\n- a.py\n"


def board(*items):
    return json.dumps(
        {
            "items": [
                {
                    "id": f"item-{n}",
                    "status": status,
                    "content": {
                        "type": "Issue",
                        "number": n,
                        "body": body,
                        "url": f"https://example.test/issues/{n}",
                        "repository": "Mascotte33/Moonlight-Control",
                    },
                }
                for n, status, body in items
            ]
        }
    )


def test_dispatcher_starts_ready_issues_up_to_two_slots(stack):
    run, started, inbox, data, *_ = stack
    run(
        board_json=board(
            (21, "Backlog", READY_BODY),
            (22, "Ready", READY_BODY),
            (23, "Ready", READY_BODY),
            (24, "Ready", READY_BODY),
        )
    )
    assert started() == ["22 0", "23 0"]
    edits = (data / "edits.txt").read_text()
    assert "--id item-22" in edits and "--id item-23" in edits and "item-24" not in edits
    assert "e686d272" in edits
    assert sum("| READY | builder started from the board" in m for m in inbox()) == 2


def test_dispatcher_fills_only_free_slots(stack):
    run, started, *_ = stack
    run(running_txt="13\n", board_json=board((22, "Ready", READY_BODY), (23, "Ready", READY_BODY)))
    assert started() == ["22 0"]
    started_before = started()
    run(running_txt="13\n22\n", board_json=board((23, "Ready", READY_BODY)))
    assert started() == started_before


def test_dispatcher_sends_an_issue_without_definition_of_ready_back(stack):
    run, started, inbox, data, *_ = stack
    run(board_json=board((25, "Ready", "## Acceptance criteria\n- x works\n")))
    assert started() == []
    assert "950dcb0a" in (data / "edits.txt").read_text()
    assert any(
        "issue #25 | SKIPPED | not ready, missing a test, a file scope" in m for m in inbox()
    )


def test_dispatcher_skips_an_issue_whose_builder_already_runs(stack):
    run, started, inbox, data, *_ = stack
    run(running_txt="22\n", board_json=board((22, "Ready", READY_BODY)))
    assert started() == []
    assert not (data / "edits.txt").exists()
    assert inbox() == []


def test_dispatcher_starts_nothing_when_the_board_move_fails(stack):
    run, started, inbox, data, *_ = stack
    (data / "edit-down").write_text("")
    run(board_json=board((22, "Ready", READY_BODY), (25, "Ready", "## Acceptance criteria\n")))
    assert started() == []
    assert inbox() == []


def test_dispatcher_does_not_count_latest_as_a_test(stack):
    run, started, inbox, *_ = stack
    body = "## Acceptance criteria\n- use the latest image\n\n## Files\n- a.py\n"
    run(board_json=board((26, "Ready", body)))
    assert started() == []
    assert any("issue #26 | SKIPPED | not ready, missing a test" in m for m in inbox())


def test_dispatcher_ignores_issues_from_other_repos(stack):
    run, started, inbox, *_ = stack
    other = json.loads(board((27, "Ready", READY_BODY)))
    other["items"][0]["content"]["repository"] = "someone/else"
    run(board_json=json.dumps(other))
    assert started() == []
    assert inbox() == []


def test_dispatcher_does_nothing_when_the_board_is_unreachable(stack):
    run, started, inbox, data, *_ = stack
    (data / "board.json").write_text("")
    run()
    assert started() == []
    assert not any("dispatcher" in m for m in inbox())


def test_running_builder_is_left_alone(stack):
    run, started, *_ = stack
    run([pr(checks="FAILURE")], running_txt="13\n")
    assert started() == []


def test_green_pr_is_merged_and_done_reaches_the_lead(stack):
    run, _, inbox, data, *_ = stack
    run([pr(review="APPROVE", test="PASS")])
    assert (data / "merged.txt").read_text().split() == ["15"]
    view = {"state": "MERGED", "headRefName": "claude/issue-13", "url": "u", "title": "Panel"}
    run([], view_json=json.dumps(view))
    assert inbox() == ["postman | PR #15 | DONE | merged: Panel | u"]


def test_needs_human_pr_is_not_merged(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "needs-human"}]
    run([p])
    assert not (data / "merged.txt").exists()


def test_needs_human_tells_lead_and_owner_once_per_labelling(stack):
    run, _, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "needs-human"}]
    p["comments"].append(
        {"createdAt": LATER, "body": "needs-human: Lead: edit .claude/settings.json\nmore"}
    )
    held = [{"number": 29, "title": "Two disagreements", "url": "i29"}]
    run([p], issues_json=json.dumps(held))
    run([p])
    toasts = (data / "toasts.txt").read_text().splitlines()
    assert toasts == [
        "Moonlight Control needs you: PR #15 | needs-human: Lead: edit .claude/settings.json | https://example.test/pull/15",
        "Moonlight Control needs you: issue #29 | Two disagreements | i29",
    ]
    asked = [m.split(" | ")[1:3] for m in inbox()]
    assert asked == [["PR #15", "NEEDS-HUMAN"], ["issue #29", "NEEDS-HUMAN"]]
    run([pr(review="APPROVE")], issues_json="[]")
    run([p])
    assert len((data / "toasts.txt").read_text().splitlines()) == 3


def test_needs_human_not_repeated_when_issue_list_fails(stack):
    run, _, _, data, *_ = stack
    p = pr()
    p["labels"] = [{"name": "needs-human"}]
    run([p])
    (data / "issues.json").write_text("")
    run([p])
    assert len((data / "toasts.txt").read_text().splitlines()) == 1


def test_one_free_retry_after_crash_second_crash_climbs(stack):
    run, started, inbox, *_ = stack
    run([], exits_txt="13 1\n")
    assert started() == ["13 0"]
    run([], exits_txt="13 137\n")
    assert started() == ["13 0", "13 1"]
    run([], exits_txt="13 0\n")
    assert started() == ["13 0", "13 1"]
    assert inbox() == ["postman | issue #13 | STALLED | builder exited without a PR |"]


def test_builder_exit_with_its_pr_reaches_the_lead(stack):
    run, _, inbox, *_ = stack
    run([pr(checks=None, branch="claude/issue-13-retry")], exits_txt="13 0\n")
    assert inbox() == [
        "builder | issue #13 | READY | builder finished, PR #15 waits for CI and verdicts"
        " | https://example.test/pull/15"
    ]


def test_builder_exit_with_a_draft_pr_is_stalled(stack):
    run, _, inbox, *_ = stack
    p = pr(checks=None)
    p["isDraft"] = True
    run([p], exits_txt="13 0\n")
    assert inbox() == [
        "postman | issue #13 | STALLED | builder exited, PR #15 is still a draft"
        " | https://example.test/pull/15"
    ]


def test_builder_exit_during_github_outage_is_reported_later(stack):
    run, _, inbox, data, scripts, state, env = stack
    (data / "exits.txt").write_text("13 0\n")
    (data / "gh-down").write_text("")
    result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(scripts / "postman.ps1"), "-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 1
    (data / "gh-down").unlink()
    run([pr(checks=None)])
    run([pr(checks=None)])
    assert [m.split(" | ")[2] for m in inbox()] == ["READY"]


def test_pr_without_ci_runs_is_stalled_once_per_head(stack):
    run, _, inbox, *_ = stack
    quiet = pr(head="e1")
    quiet["statusCheckRollup"] = []
    run([quiet])
    run([quiet])
    assert inbox() == [
        "postman | PR #15 | STALLED | no CI run 30 min after the head | https://example.test/pull/15"
    ]
    quiet["headRefOid"] = "e2"
    run([quiet])
    assert len(inbox()) == 2


def draft_skipped_ci(p):
    p["statusCheckRollup"] = [
        {"name": n, "workflowName": "CI", "conclusion": "SKIPPED"}
        for n in ("python", "ansible", "ansible-role")
    ] + [{"name": "record", "workflowName": "Progress GIF", "conclusion": "SUCCESS"}]
    return p


def test_head_with_only_skipped_ci_is_never_merged_and_stalls_as_no_ci(stack):
    run, _, inbox, data, *_ = stack
    run([draft_skipped_ci(pr(review="APPROVE", test="PASS"))])
    assert not (data / "merged.txt").exists()
    assert inbox() == [
        "postman | PR #15 | STALLED | no CI run 30 min after the head | https://example.test/pull/15"
    ]


def test_green_check_from_another_workflow_is_not_green_ci(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"] = [
        {"name": "record", "workflowName": "Progress GIF", "conclusion": "SUCCESS"}
    ]
    run([p])
    assert not (data / "merged.txt").exists()


def test_skipped_draft_run_beside_a_green_ready_run_still_merges(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"] += draft_skipped_ci(pr())["statusCheckRollup"]
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_wait_inbox_heartbeat_when_nothing_arrives(stack):
    _, _, _, _, scripts, state, env = stack
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            PWSH,
            "-NoProfile",
            "-File",
            str(scripts / "wait-inbox.ps1"),
            "-StateDir",
            str(state),
            "-PollSeconds",
            "1",
            "-HeartbeatMinutes",
            "0",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "| HEARTBEAT |" in result.stdout


def test_usage_limit_pauses_everything_and_tells_the_lead_once(stack):
    run, started, inbox, *_ = stack
    run([pr(checks="FAILURE")], usage_txt=usage(status="rejected"))
    run([pr(checks="FAILURE")])
    assert started() == []
    msgs = inbox()
    assert len(msgs) == 1
    assert "| PAUSED | five_hour limit reached" in msgs[0]


def test_expired_limit_does_not_pause(stack):
    run, started, *_ = stack
    run([pr(checks="FAILURE")], usage_txt=usage(status="rejected", resets_in=-60))
    assert started() == ["13 1"]


def test_auditor_runs_on_last_day_only_with_budget_left(stack):
    run, started, inbox, *_ = stack
    run([], usage_txt=usage(week_util=0.5, week_resets_in=5 * 86400))
    assert started() == []
    run([], usage_txt=usage(week_util=0.5, week_resets_in=10 * 3600))
    run([])
    assert started() == ["auditor"]


def test_auditor_skipped_when_week_is_nearly_used(stack):
    run, started, inbox, *_ = stack
    run([], usage_txt=usage(week_util=0.85, week_resets_in=10 * 3600))
    assert started() == []
    assert "| auditor | SKIPPED | weekly usage 85" in inbox()[0]


def test_wait_inbox_prints_messages_in_order_and_files_them(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "2-b.msg").write_text("second")
    (inbox / "1-a.msg").write_text("first")
    result = subprocess.run(  # noqa: S603 - fixed argv
        [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout.split() == ["first", "second"]
    assert list(inbox.glob("*.msg")) == []
    assert len(list((inbox / "done").glob("*.msg"))) == 2


def test_wait_inbox_holds_messages_while_paused(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    paused = {"pausedUntil": int(time.time()) + 3600}
    (state / "postman.json").write_text(json.dumps(paused))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run(argv + ["-PollSeconds", "1"], env=env, capture_output=True, timeout=8)  # noqa: S603
    assert [p.name for p in inbox.glob("*.msg")] == ["1-a.msg"]


def test_wait_inbox_sends_no_heartbeat_while_paused(stack):
    _, _, _, _, scripts, state, env = stack
    paused = {"pausedUntil": int(time.time()) + 3600}
    (state / "postman.json").write_text(json.dumps(paused))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    argv += ["-PollSeconds", "1", "-HeartbeatMinutes", "0"]
    with pytest.raises(subprocess.TimeoutExpired) as e:
        subprocess.run(argv, env=env, capture_output=True, timeout=8)  # noqa: S603
    assert b"HEARTBEAT" not in (e.value.stdout or b"")


def test_wait_inbox_delivers_waiting_messages_before_any_heartbeat(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    result = subprocess.run(  # noqa: S603 - fixed argv
        argv + ["-HeartbeatMinutes", "0"], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.stdout.split() == ["first"]


def test_github_outage_sends_no_false_failures(stack):
    run, _, inbox, data, scripts, state, env = stack
    run([pr(review="APPROVE")])
    (data / "gh-down").write_text("")
    result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(scripts / "postman.ps1"), "-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 1
    (data / "gh-down").unlink()
    run([pr(review="APPROVE")])
    assert not_stalled(inbox()) == []


def test_pending_checks_do_not_merge(stack):
    run, started, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"].append({"name": "ansible", "conclusion": ""})
    run([p])
    assert not (data / "merged.txt").exists()
    assert started() == []
    assert inbox() == []


def test_approved_pr_with_failed_functional_test_is_not_merged(stack):
    run, started, _, data, *_ = stack
    run([pr(review="APPROVE", test="FAIL")])
    assert not (data / "merged.txt").exists()
    assert started() == ["13 1"]


def test_skipped_functional_test_with_approve_merges(stack):
    run, _, _, data, *_ = stack
    run([pr(review="APPROVE", test="SKIPPED")])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_draft_pr_is_neither_merged_nor_fixed(stack):
    run, started, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["isDraft"] = True
    run([p])
    q = pr(number=16, branch="claude/issue-14", checks="FAILURE")
    q["isDraft"] = True
    run([q])
    assert not (data / "merged.txt").exists()
    assert started() == []
    assert inbox() == []


def test_closed_unmerged_pr_reaches_the_lead_as_failed_and_resets_the_ladder(stack):
    run, started, inbox, *_ = stack
    run([pr(head="c1", checks="FAILURE")])
    assert started() == ["13 1"]
    view = {"state": "CLOSED", "headRefName": "claude/issue-13", "url": "u", "title": "Panel"}
    run([], view_json=json.dumps(view))
    assert inbox() == ["postman | PR #15 | FAILED | closed: Panel | u"]
    run([pr(number=20, head="d1", checks="FAILURE")])
    assert started() == ["13 1", "13 1"]


def test_safety_critical_green_pr_merges_like_any_other(stack):
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["labels"] = [{"name": "safety-critical"}]
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_verdict_on_an_earlier_head_does_not_merge_a_later_backdated_head(stack):
    run, _, _, data, *_ = stack
    p = pr(head="f" * 40, review="APPROVE", test="PASS")
    p["commits"] = [
        {"oid": "e" * 40, "committedDate": "2026-11-24T09:00:00Z"},
        {"oid": "f" * 40, "committedDate": HEAD_TIME},
    ]
    p["comments"] = [
        {"createdAt": LATER, "body": f"REVIEW: APPROVE\n<!-- reviewed-sha: {'e' * 40} -->"},
        {"createdAt": LATER, "body": f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {'e' * 40} -->"},
    ]
    run([p])
    assert not (data / "merged.txt").exists()


def test_green_pr_that_now_conflicts_gets_a_rebase_round(stack):
    run, started, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["mergeable"] = "CONFLICTING"
    run([p])
    assert not (data / "merged.txt").exists()
    assert started() == ["13 3"]


def test_open_pr_that_drops_off_the_list_is_not_reported_failed(stack):
    run, _, inbox, *_ = stack
    run([pr(number=15)])
    view = {"state": "OPEN", "headRefName": "claude/issue-13", "url": "u", "title": "Panel"}
    run([], view_json=json.dumps(view))
    assert not_stalled(inbox()) == []


def human(oid, at=HEAD_TIME):
    return {
        "oid": oid,
        "committedDate": at,
        "authors": [{"login": "Mascotte33"}, {"login": "claude"}],
    }


def bot_commit(oid, at=LATER):
    return {
        "oid": oid,
        "committedDate": at,
        "authors": [{"login": "github-actions[bot]"}, {"login": "claude"}],
    }


def verdicts(review_sha, test_sha, at="2026-11-24T12:00:00Z"):
    return [
        {"createdAt": at, "body": f"REVIEW: APPROVE\n<!-- reviewed-sha: {review_sha} -->"},
        {"createdAt": at, "body": f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {test_sha} -->"},
    ]


def test_verdicts_bound_to_the_current_head_merge(stack):
    run, _, _, data, *_ = stack
    h = "a" * 40
    p = pr(head=h)
    p["commits"] = [human(h)]
    p["comments"] = verdicts(h, h)
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_review_carried_by_the_gate_to_the_tester_commit_merges(stack):
    run, _, _, data, *_ = stack
    h, t = "a" * 40, "b" * 40
    p = pr(head=t)
    p["commits"] = [human(h), bot_commit(t)]
    carried = f"REVIEW: APPROVE (carried over from {h})\n<!-- reviewed-sha: {t} -->"
    p["comments"] = [*verdicts(h, t), {"createdAt": LATER, "body": carried}]
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_review_of_an_earlier_head_is_not_reused_for_a_bot_head(stack):
    run, _, _, data, *_ = stack
    h, t = "a" * 40, "b" * 40
    p = pr(head=t)
    p["commits"] = [human(h), bot_commit(t)]
    p["comments"] = verdicts(h, t)
    run([p])
    assert not (data / "merged.txt").exists()


def test_head_verdicts_count_whatever_their_comment_time(stack):
    run, _, _, data, *_ = stack
    h = "a" * 40
    p = pr(head=h)
    p["commits"] = [human(h, at="2026-11-24T12:00:00Z")]
    p["comments"] = verdicts(h, h, at="2026-11-24T09:00:00Z")
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]


def test_human_commit_after_tester_commit_needs_new_verdicts(stack):
    run, _, _, data, *_ = stack
    h, t, h2 = "a" * 40, "b" * 40, "c" * 40
    p = pr(head=h2)
    p["commits"] = [human(h), bot_commit(t), human(h2, at="2026-11-24T11:30:00Z")]
    p["comments"] = verdicts(h, t, at="2026-11-24T12:00:00Z")
    run([p])
    assert not (data / "merged.txt").exists()


def test_stalled_rerun_waits_thirty_minutes_after_the_head(stack):
    run, _, _, data, *_ = stack
    p = pr(head="r1", review="APPROVE")
    p["commits"] = [
        human("r1", at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600)))
    ]
    run([p])
    assert not (data / "rerun.txt").exists()


def test_ai_runs_done_without_a_verdict_stall_at_once(stack):
    run, _, inbox, data, *_ = stack
    p = pr(head="r1", review="APPROVE")
    p["commits"] = [
        human("r1", at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600)))
    ]
    (data / "ai-runs.json").write_text('[{"status": "completed"}]')
    run([p])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert [m.split(" | ")[2] for m in inbox()] == ["STALLED"]


def test_red_ci_on_a_branch_behind_main_is_updated_not_sent_to_a_fix_round(stack):
    run, started, inbox, data, *_ = stack
    run([pr(head="u1", checks="FAILURE")], annotations_txt="3")
    assert (data / "updated.txt").read_text().split() == ["15"]
    assert started() == []
    assert inbox() == []


def test_red_ci_on_an_up_to_date_branch_still_gets_a_fix_round(stack):
    run, started, _, data, *_ = stack
    run([pr(head="u1", checks="FAILURE")], annotations_txt="0")
    assert not (data / "updated.txt").exists()
    assert started() != []


def test_failed_branch_update_falls_back_to_a_fix_round(stack):
    run, started, _, data, *_ = stack
    (data / "update-fails").write_text("")
    run([pr(head="u1", checks="FAILURE")], annotations_txt="3")
    assert started() != []


def test_stalled_rerun_happens_again_for_a_new_head(stack):
    run, _, _, data, *_ = stack
    run([pr(head="r1", review="APPROVE")])
    run([pr(head="r2", review="APPROVE")])
    assert (data / "rerun.txt").read_text().split() == ["7", "7"]


def test_red_or_fully_judged_prs_are_not_rerun(stack):
    run, _, _, data, *_ = stack
    run([pr(head="r1", checks="FAILURE")])
    held = pr(number=16, head="r2", branch="claude/issue-14", review="APPROVE", test="PASS")
    held["labels"] = [{"name": "needs-human"}]
    run([held])
    pending = pr(number=17, head="r3", branch="claude/issue-15")
    pending["statusCheckRollup"].append({"name": "ansible", "conclusion": ""})
    run([pending])
    assert not (data / "rerun.txt").exists()
    assert not (data / "merged.txt").exists()


def test_conflict_on_leads_own_branch_goes_to_the_inbox(stack):
    run, started, inbox, data, *_ = stack
    p = pr(branch="claude/postman", review="APPROVE", test="PASS")
    p["mergeable"] = "CONFLICTING"
    run([p])
    assert not (data / "merged.txt").exists()
    assert started() == []
    assert inbox() == [
        "postman | PR #15 | FAILED | merge conflict; your branch, fix it yourself | https://example.test/pull/15"
    ]


def test_closed_suffix_branch_pr_resets_the_issue_ladder(stack):
    run, started, inbox, *_ = stack
    branch = "claude/issue-29-hooks-followups"
    run([pr(number=32, head="h1", checks="FAILURE", branch=branch)])
    assert started() == ["29 1"]
    view = {"state": "CLOSED", "headRefName": branch, "url": "u", "title": "Hooks"}
    run([], view_json=json.dumps(view))
    assert inbox() == ["postman | PR #32 | FAILED | closed: Hooks | u"]
    run([pr(number=33, head="h2", checks="FAILURE", branch=branch)])
    assert started() == ["29 1", "29 1"]


@pytest.mark.parametrize(
    ("branch", "expected_start", "lead_message"),
    [
        ("claude/issue-290", ["290 1"], False),
        ("claude/issue-29_x", ["29 1"], False),
        ("claude/issues-29", [], True),
        ("feature/claude/issue-29", [], True),
        ("claude/issue-", [], True),
    ],
)
def test_builder_branch_pattern_boundaries(stack, branch, expected_start, lead_message):
    run, started, inbox, *_ = stack
    run([pr(checks="FAILURE", branch=branch)])
    assert started() == expected_start
    assert bool(inbox()) == lead_message


def test_wait_inbox_delivers_when_postman_state_is_corrupt(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("first")
    (state / "postman.json").write_text('{"issues":{')
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["first"]


def test_wait_inbox_releases_messages_when_the_pause_ends(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("held")
    (state / "postman.json").write_text(json.dumps({"pausedUntil": int(time.time()) + 3}))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    started = time.time()
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["held"]
    assert time.time() - started >= 2
    assert list(inbox.glob("*.msg")) == []


def test_wait_inbox_ignores_a_pause_that_already_ended(stack):
    _, _, _, _, scripts, state, env = stack
    inbox = state / "inbox"
    inbox.mkdir()
    (inbox / "1-a.msg").write_text("now")
    (state / "postman.json").write_text(json.dumps({"pausedUntil": 1, "issues": {}}))
    argv = [PWSH, "-NoProfile", "-File", str(scripts / "wait-inbox.ps1"), "-StateDir", str(state)]
    out = subprocess.run(  # noqa: S603 - fixed argv
        [*argv, "-PollSeconds", "1"], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stdout.split() == ["now"]


def test_needs_human_not_repeated_when_gh_issue_list_exits_nonzero(stack):
    run, _, inbox, data, _, _, env = stack
    gh = Path(env["PATH"].split(":")[0]) / "gh"
    gh.write_text(
        gh.read_text().replace(
            f'"issue list") [ -e "{data}/gh-down" ]',
            f'"issue list") [ -e "{data}/issues-down" ]',
        )
    )
    p = pr()
    p["labels"] = [{"name": "needs-human"}]
    held = [{"number": 29, "title": "Two disagreements", "url": "i29"}]
    run([p], issues_json=json.dumps(held))
    (data / "issues-down").write_text("")
    run([p])
    (data / "issues-down").unlink()
    run([p], issues_json=json.dumps(held))
    assert len((data / "toasts.txt").read_text().splitlines()) == 2
    assert len([m for m in not_stalled(inbox()) if "| board |" not in m]) == 2


def test_stall_timer_is_timezone_independent(stack):
    run, _, _, data, _, _, env = stack
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        env["TZ"] = tz
        p = pr(head=f"tz{tz[-3:]}", review="APPROVE")
        p["commits"] = [human(p["headRefOid"], at=recent)]
        run([p])
    assert not (data / "rerun.txt").exists()


def test_notify_user_unicode_quote_in_title_is_data_not_code(tmp_path):
    script = AGENTS / "notify-user.ps1"
    probe = (
        "function Start-Process { param($f, $WindowStyle, $ArgumentList)"
        " $e = $ArgumentList[-1];"
        " $c = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($e));"
        " $c = $c.Replace('Add-Type -AssemblyName PresentationFramework',"
        " 'Write-Output \"T=$Title\"; return');"
        " Invoke-Expression $c };"
        f" & '{script}' -Title \"x\u2019; Write-Output INJECTED; \u2019\" -Text t -Url https://github.com/a"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [PWSH, "-NoProfile", "-Command", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    ).stdout
    assert "INJECTED" not in out.replace("; Write-Output INJECTED; ", "")
    assert "T=x\u2019; Write-Output INJECTED; \u2019" in out


LOCAL_RUNNER = '["self-hosted","linux","control"]'


def failed_run(run_id=41):
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return json.dumps([{"databaseId": run_id, "createdAt": created}])


def unstarted_jobs():
    return json.dumps({"jobs": [{"databaseId": 9, "conclusion": "failure", "steps": []}]})


def test_billing_block_moves_ci_to_the_local_runner_and_reruns_once(stack):
    run, _, inbox, data, *_ = stack
    billing = "The job was not started because recent account payments have failed."
    files = {
        "failed-runs_json": failed_run(),
        "run-view_json": unstarted_jobs(),
        "annotations_txt": billing,
    }
    run([], **files)
    run([], **files)
    assert (data / "var.txt").read_text().strip() == LOCAL_RUNNER
    assert (data / "rerun.txt").read_text().split() == ["41"]
    assert [m.split(" | ")[2] for m in inbox()] == ["INFRA"]


def test_billing_block_without_a_switched_variable_reruns_nothing(stack):
    run, _, inbox, data, *_ = stack
    (data / "var-locked").write_text("")
    billing = "The job was not started because recent account payments have failed."
    files = {
        "failed-runs_json": failed_run(),
        "run-view_json": unstarted_jobs(),
        "annotations_txt": billing,
    }
    run([], **files)
    assert not (data / "rerun.txt").exists()
    assert [m.split(" | ")[2] for m in inbox()] == ["FAILED"]


def test_ordinary_failure_keeps_github_runners(stack):
    run, _, inbox, data, *_ = stack
    files = {"failed-runs_json": failed_run(), "run-view_json": unstarted_jobs()}
    run([], annotations_txt="Process exited with code 1", **files)
    assert not (data / "var.txt").exists()
    assert not (data / "rerun.txt").exists()
    assert inbox() == []


def test_local_runner_probes_github_once_per_day(stack):
    run, _, inbox, data, _, state, _ = stack
    (data / "var.txt").write_text(LOCAL_RUNNER)
    (state / "postman.json").write_text(json.dumps({"ciRunnerProbe": "2000-01-01"}))
    run([])
    assert not (data / "var.txt").exists()
    (data / "var.txt").write_text(LOCAL_RUNNER)
    run([])
    assert (data / "var.txt").read_text().strip() == LOCAL_RUNNER
    assert [m.split(" | ")[2] for m in inbox()] == ["INFO"]


def _git(cwd, *args):
    return subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        [GIT, "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _postman_checkout(tmp_path, scripts):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    agents = repo / "scripts" / "agents"
    agents.mkdir(parents=True)
    for f in scripts.iterdir():
        shutil.copy(f, agents / f.name)
    (repo / "scripts" / "ci").mkdir()
    shutil.copy(ROOT / "scripts" / "ci" / "verdict.py", repo / "scripts" / "ci" / "verdict.py")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "switch", "-q", "--detach")
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    (other / "new.txt").write_text("x")
    _git(other, "add", ".")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "two")
    _git(other, "push", "-q", "origin", "main")
    return repo, _git(other, "rev-parse", "HEAD")


def _run_postman(repo, state, env):
    subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [
            PWSH,
            "-NoProfile",
            "-File",
            str(repo / "scripts" / "agents" / "postman.ps1"),
            "-StateDir",
            str(state),
        ],
        env=env,
        check=True,
        capture_output=True,
        timeout=120,
    )


def _checkout_msgs(state):
    return [
        p.read_text().strip()
        for p in sorted((state / "inbox").glob("*.msg"))
        if "| checkout |" in p.read_text()
    ]


def test_postman_moves_a_clean_detached_checkout_to_latest_main(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert _checkout_msgs(state) == []


def test_postman_moves_a_clean_branch_checkout_to_detached_latest_main(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    _git(repo, "switch", "-q", "main")
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert (
        subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
            [GIT, "-C", str(repo), "symbolic-ref", "-q", "HEAD"], capture_output=True
        ).returncode
        == 1
    )
    assert _checkout_msgs(state) == []


def test_postman_leaves_a_dirty_checkout_alone_and_reports_once(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    (repo / "wip.txt").write_text("x")
    before = _git(repo, "rev-parse", "HEAD")
    short = _git(repo, "rev-parse", "--short", "HEAD")
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / "wip.txt").read_text() == "x"
    assert _checkout_msgs(state) == [
        "postman | checkout | FAILED | dirty checkout, 1 files changed, "
        f"running {short} not origin/main |"
    ]
    assert json.loads((state / "postman.json").read_text())["checkoutDirty"] is True


def test_postman_dirty_spell_after_a_clean_update_reports_again(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    (repo / "wip.txt").write_text("x")
    _run_postman(repo, state, env)
    (repo / "wip.txt").unlink()
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert json.loads((state / "postman.json").read_text())["checkoutDirty"] is False
    (repo / "other.txt").write_text("y")
    _run_postman(repo, state, env)
    short = _git(repo, "rev-parse", "--short", "HEAD")
    msgs = _checkout_msgs(state)
    assert len(msgs) == 2
    assert f"dirty checkout, 1 files changed, running {short} not origin/main" in msgs[1]


def test_postman_keeps_checkout_when_origin_is_unreachable(stack, tmp_path):
    run, started, inbox, data, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    before = _git(repo, "rev-parse", "HEAD")
    (data / "prs.json").write_text(json.dumps([pr(review="APPROVE", test="PASS")]))
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | checkout | FAILED | git fetch failed: ")
    assert "missing.git" in msgs[0]
    assert (data / "merged.txt").read_text().split() == ["15", "15"]


def test_postman_failed_switch_reports_once_then_resets(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    before = _git(repo, "rev-parse", "HEAD")
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | checkout | FAILED | git switch failed: ")
    lock.unlink()
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert json.loads((state / "postman.json").read_text())["checkoutSwitchFailed"] is False


def test_postman_fetch_failure_message_drops_url_credentials(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    bin_dir = Path(env["PATH"].split(":")[0])
    (bin_dir / "git").write_text(
        "#!/bin/bash\n"
        'if [ "$1" = fetch ]; then '
        "echo \"fatal: unable to access 'https://bot:s3cret@example.test/x.git/': refused\" >&2; "
        "exit 128; fi\n"
        f'exec {GIT} "$@"\n'
    )
    (bin_dir / "git").chmod(0o755)
    _run_postman(repo, state, env)
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert "s3cret" not in msgs[0]
    assert "https://example.test/x.git/" in msgs[0]


def test_postman_never_touches_a_repo_it_is_only_nested_in(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    nested = repo / "nested"
    shutil.copytree(repo / "scripts", nested / "scripts")
    before = _git(repo, "rev-parse", "HEAD")
    _run_postman(nested, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _checkout_msgs(state) == []


def test_dispatcher_skipped_issue_does_not_use_a_slot(stack):
    run, started, inbox, data, *_ = stack
    run(
        board_json=board(
            (31, "Ready", "no sections"),
            (32, "Ready", READY_BODY),
            (33, "Ready", READY_BODY),
        )
    )
    assert started() == ["32 0", "33 0"]
    assert any("issue #31 | SKIPPED" in m for m in inbox())


def test_dispatcher_ignores_issues_not_in_ready(stack):
    run, started, inbox, data, *_ = stack
    run(board_json=board((41, "In progress", READY_BODY), (42, "Review", READY_BODY)))
    assert started() == []
    assert inbox() == []


def test_conflict_rebase_round_does_not_climb_the_ladder(stack):
    run, started, *_ = stack
    p = pr(head="c1", review="APPROVE", test="PASS")
    p["mergeable"] = "CONFLICTING"
    run([p])
    run([pr(head="c2", checks="FAILURE")])
    assert started() == ["13 3", "13 1"]


def test_judged_pr_behind_main_is_updated_before_it_goes_red(stack):
    run, started, inbox, data, *_ = stack
    p = pr(head="b1", review="APPROVE", test="PASS")
    p["statusCheckRollup"] = []
    run([p], annotations_txt="4")
    run([p], annotations_txt="4")
    assert (data / "updated.txt").read_text().split() == ["15"]
    assert started() == []


def test_pr_with_pending_checks_or_missing_verdicts_is_not_updated(stack):
    run, _, _, data, *_ = stack
    pending = pr(head="p1")
    pending["statusCheckRollup"].append({"name": "ansible", "conclusion": ""})
    unjudged = pr(number=16, head="p2", branch="claude/issue-14", review="APPROVE")
    run([pending, unjudged], annotations_txt="4")
    assert not (data / "updated.txt").exists()


def test_quoted_functional_test_pass_is_not_a_verdict(stack):
    run, started, _, data, *_ = stack
    p = pr(head="a" * 40, review="APPROVE")
    p["comments"].append(
        {
            "createdAt": LATER,
            "body": f"Merge needs FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {'a' * 40} -->",
        }
    )
    run([p])
    assert not (data / "merged.txt").exists()


def test_verdict_from_untrusted_author_does_not_merge(stack):
    run, _, _, data, *_ = stack
    p = pr(head="a" * 40, review="APPROVE", test="PASS")
    for c in p["comments"]:
        c["user"] = {"login": "Mascotte33"}
    run([p])
    assert not (data / "merged.txt").exists()


def test_verdict_without_sha_marker_does_not_merge(stack):
    run, _, _, data, *_ = stack
    p = pr(head="a" * 40)
    p["comments"] = [
        {"createdAt": LATER, "body": "REVIEW: APPROVE"},
        {"createdAt": LATER, "body": "FUNCTIONAL-TEST: PASS"},
    ]
    run([p])
    assert not (data / "merged.txt").exists()


def test_unknown_verdict_value_stalls_once_and_does_not_merge(stack):
    run, started, inbox, data, *_ = stack
    p = pr(head="a" * 40, review="APPROVE", test="ERROR")
    run([p])
    run([p])
    assert not (data / "merged.txt").exists()
    assert started() == []
    assert [m.split(" | ")[2:4] for m in inbox()] == [
        ["STALLED", "a verdict comment has a value verdict.py does not allow"]
    ]


def test_tester_fallback_infra_still_reruns_the_tester(stack):
    run, _, _, data, *_ = stack
    p = pr(head="f3", review="APPROVE")
    p["comments"].append(
        {
            "createdAt": LATER,
            "body": "FUNCTIONAL-TEST: INFRA (no verdict)\n<!-- tester-fallback-sha: f3 -->",
        }
    )
    run([p])
    assert (data / "rerun.txt").read_text().split() == ["7"]


def test_valid_verdict_on_newest_head_wins_over_unknown_value_on_older_head(stack):
    run, _, inbox, data, *_ = stack
    h, t = "a" * 40, "b" * 40
    p = pr(head=t)
    p["commits"] = [human(h), bot_commit(t)]
    p["comments"] = [
        *verdicts(t, t),
        {
            "createdAt": "2026-11-24T12:30:00Z",
            "body": f"FUNCTIONAL-TEST: ERROR\n<!-- tested-sha: {h} -->",
        },
    ]
    run([p])
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert not_stalled(inbox()) == inbox()


def test_unknown_value_on_newest_head_stalls_even_with_valid_older_head(stack):
    run, _, inbox, data, *_ = stack
    h, t = "a" * 40, "b" * 40
    p = pr(head=t)
    p["commits"] = [human(h), bot_commit(t)]
    p["comments"] = [
        *verdicts(h, h),
        {
            "createdAt": "2026-11-24T12:30:00Z",
            "body": f"FUNCTIONAL-TEST: ERROR\n<!-- tested-sha: {t} -->",
        },
    ]
    run([p])
    assert not (data / "merged.txt").exists()
    assert [m.split(" | ")[2] for m in inbox()] == ["STALLED"]


def wsl_messages(inbox):
    return [m for m in inbox() if m.startswith("postman | wsl | FAILED |")]


def wsl_outage(stack, mode, extra=()):
    run, started, inbox, data, _, state, _ = stack
    (data / "running.txt").write_text("13\n")
    run([pr(test="FAIL")])
    before = json.loads((state / "postman.json").read_text())
    (data / mode).write_text("")
    started_before = started()
    t0 = time.time()
    run([pr(test="FAIL", head="bbb")], code=1, extra=extra)
    after = json.loads((state / "postman.json").read_text())
    assert started() == started_before
    assert after["issues"] == before["issues"]
    assert after["finished"] == before["finished"]
    return time.time() - t0


def test_wsl_error_text_is_not_read_as_issue_numbers(stack):
    _, _, inbox, *_ = stack
    wsl_outage(stack, "wsl-fail")
    assert len(wsl_messages(inbox)) == 1


def test_hung_wsl_is_killed_after_the_timeout(stack):
    _, _, inbox, *_ = stack
    assert wsl_outage(stack, "wsl-hang", extra=("-WslTimeoutSec", "2")) < 30
    assert len(wsl_messages(inbox)) == 1


def test_second_run_during_the_same_outage_sends_no_second_message(stack):
    run, _, inbox, data, *_ = stack
    wsl_outage(stack, "wsl-fail")
    run([pr(test="FAIL", head="ccc")], code=1)
    assert len(wsl_messages(inbox)) == 1
    (data / "wsl-fail").unlink()
    run([pr(test="FAIL", head="ddd")])
    (data / "wsl-fail").write_text("")
    run([], code=1)
    assert len(wsl_messages(inbox)) == 2


def test_only_plain_numbers_from_wsl_are_used(stack):
    run, started, _, _, _, state, _ = stack
    run([], running_txt="The\nError\n13\n", exits_txt="Th\n13 x\n 7 1\n")
    assert "Th" not in (state / "postman.json").read_text()
    assert started() == ["7 0"]


def test_exit_files_are_taken_before_a_builder_is_restarted(stack):
    run, started, _, data, *_ = stack
    (data / "restart-crashes").write_text("")
    run([], exits_txt="7 1\n")
    assert "mlc-builder-7.exit.taken" in (data / "removed.txt").read_text()
    assert (data / "exits.txt").read_text() == "7 1\n"
    run([])
    assert started() == ["7 0", "7 1"]


def test_failed_exit_file_removal_starts_nothing_and_keeps_state(stack):
    run, started, inbox, data, _, state, _ = stack
    run([])
    before = json.loads((state / "postman.json").read_text())
    (data / "rm-fail").write_text("")
    run([], code=1, exits_txt="7 1\n")
    assert started() == []
    assert json.loads((state / "postman.json").read_text())["issues"] == before["issues"]
    assert len(wsl_messages(inbox)) == 1


def run_read_exits(scripts, home):
    return subprocess.run(  # noqa: S603 - fixed argv, temporary HOME
        [shutil.which("bash"), str(scripts / "read-exits.sh")],
        env=dict(os.environ, HOME=str(home)),
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_exit_script_succeeds_with_no_exit_files(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    result = run_read_exits(scripts, home)
    assert result.returncode == 0
    assert result.stdout == ""


def test_exit_script_takes_files_aside_and_prints_codes(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    (home / "mlc-builder-7.exit").write_text("1\n")
    (home / "mlc-builder-9.exit.taken").write_text("0\n")
    result = run_read_exits(scripts, home)
    assert result.returncode == 0
    assert sorted(result.stdout.split("\n")[:-1]) == ["7 1", "9 0"]
    assert not (home / "mlc-builder-7.exit").exists()
    assert (home / "mlc-builder-7.exit.taken").exists()


def test_leftover_taken_file_does_not_swallow_a_new_exit_of_the_same_issue(stack, tmp_path):
    scripts = stack[4]
    home = tmp_path / "home"
    home.mkdir()
    (home / "mlc-builder-7.exit.taken").write_text("1\n")
    (home / "mlc-builder-7.exit").write_text("137\n")
    first = run_read_exits(scripts, home)
    assert first.returncode == 0
    assert first.stdout == "7 1\n"
    assert (home / "mlc-builder-7.exit").read_text() == "137\n"
    (home / "mlc-builder-7.exit.taken").unlink()
    second = run_read_exits(scripts, home)
    assert second.stdout == "7 137\n"


def test_exit_files_are_removed_only_after_state_is_saved(stack):
    run, started, _, data, _, state, _ = stack
    run([], exits_txt="7 0\n")
    assert "mlc-builder-7.exit.taken" in (data / "removed.txt").read_text()
    assert json.loads((state / "postman.json").read_text())["issues"]["7"]["crashes"] == 0


SYNC_BODY = READY_BODY
BUSY = "98\n99\n"


def issue(n, state="OPEN", labels=(), body=SYNC_BODY, created="2026-11-01T00:00:00Z"):
    return {
        "number": n,
        "state": state,
        "createdAt": created,
        "body": body,
        "url": f"https://example.test/issues/{n}",
        "labels": [{"name": label} for label in labels],
    }


def edits(data):
    f = data / "edits.txt"
    lines = f.read_text().split("\n")[:-1] if f.exists() else []
    return [
        (ln.split("--id ")[1].split()[0], ln.split("--single-select-option-id ")[1]) for ln in lines
    ]


def board_with_labels(rows, issues):
    data = json.loads(board(*rows))
    by_number = {i["number"]: [lb["name"] for lb in i["labels"]] for i in issues}
    for it in data["items"]:
        it["labels"] = by_number.get(it["content"]["number"], [])
    return json.dumps(data)


def sync(stack, status, issues, prs=None, running=""):
    run, _, _, data, *_ = stack
    run(
        prs,
        board_json=board_with_labels([(issues[0]["number"], status, SYNC_BODY)], issues),
        issues_all_json=json.dumps(issues),
        running_txt=running,
    )
    return edits(data)


@pytest.mark.parametrize(
    ("status", "state", "labels", "prs", "expected"),
    [
        ("In progress", "CLOSED", (), None, "o-Done"),
        ("Review", "CLOSED", (), None, "o-Done"),
        ("Backlog", "CLOSED", (), None, "o-Done"),
        ("Ready", "OPEN", ("blocked",), None, "o-Backlog"),
        ("In progress", "OPEN", ("blocked",), None, "o-Backlog"),
        ("In progress", "OPEN", ("split",), None, "o-Backlog"),
        ("Ready", "OPEN", ("needs-human",), None, "o-Backlog"),
        ("In progress", "OPEN", (), [pr(number=5, branch="claude/issue-31")], "o-Review"),
        ("Review", "OPEN", (), None, "o-Inprogress"),
        (
            "Review",
            "OPEN",
            (),
            [dict(pr(number=5, branch="claude/issue-31"), isDraft=True)],
            "o-Inprogress",
        ),
        ("", "OPEN", (), None, "o-Backlog"),
    ],
)
def test_board_sync_rule_table(stack, status, state, labels, prs, expected):
    out = sync(stack, status, [issue(31, state, labels)], prs)
    assert out == [("item-31", expected)]


@pytest.mark.parametrize(
    ("status", "labels", "prs", "running"),
    [
        ("Done", (), None, ""),
        ("In progress", ("blocked",), None, "31\n"),
        ("In progress", (), None, ""),
        ("Review", (), [pr(number=5, branch="claude/issue-31")], ""),
        ("Review", ("needs-human",), None, ""),
        ("Backlog", (), None, ""),
    ],
)
def test_board_sync_leaves_correct_items_alone(stack, status, labels, prs, running):
    state = "CLOSED" if status == "Done" else "OPEN"
    assert sync(stack, status, [issue(31, state, labels)], prs, running) == []


def test_board_sync_never_moves_done_back_out(stack):
    assert sync(stack, "Done", [issue(31, "OPEN")]) == []


def test_board_sync_promotes_oldest_agent_ready_up_to_three(stack):
    run, _, _, data, *_ = stack
    issues = [
        issue(n, labels=("agent-ready",), created=f"2026-11-0{n - 30}T00:00:00Z")
        for n in (35, 34, 33, 32, 31)
    ]
    run(
        board_json=board(*[(n, "Backlog", SYNC_BODY) for n in (31, 32, 33, 34, 35)]),
        issues_all_json=json.dumps(issues),
    )
    assert [e for e in edits(data) if e[1] == "o-Ready"] == [
        ("item-31", "o-Ready"),
        ("item-32", "o-Ready"),
        ("item-33", "o-Ready"),
    ]


def test_board_sync_counts_existing_ready_against_the_limit(stack):
    run, _, _, data, *_ = stack
    run(
        running_txt=BUSY,
        board_json=board(
            (31, "Ready", SYNC_BODY),
            (32, "Ready", SYNC_BODY),
            (33, "Backlog", SYNC_BODY),
            (34, "Backlog", SYNC_BODY),
        ),
        issues_all_json=json.dumps([issue(n, labels=("agent-ready",)) for n in (31, 32, 33, 34)]),
    )
    assert edits(data) == [("item-33", "o-Ready")]


@pytest.mark.parametrize(
    ("labels", "body"),
    [
        (("agent-ready", "machine"), SYNC_BODY),
        (("agent-ready", "blocked"), SYNC_BODY),
        (("agent-ready", "needs-human"), SYNC_BODY),
        ((), SYNC_BODY),
        (("agent-ready",), "## Acceptance criteria\n- x, a test\n"),
        (("agent-ready",), "## Files\n- a.py\nA test.\n"),
        (("agent-ready",), "## Acceptance criteria\n- x\n\n## Files\n- a.py\n"),
    ],
)
def test_board_sync_does_not_promote_ineligible_issues(stack, labels, body):
    run, _, _, data, *_ = stack
    run(
        board_json=board((31, "Backlog", body)),
        issues_all_json=json.dumps([issue(31, labels=labels, body=body)]),
    )
    assert not [e for e in edits(data) if e[1] == "o-Ready"]


def test_board_sync_is_idempotent(stack):
    run, _, _, data, *_ = stack
    issues = [issue(31, "CLOSED"), issue(32, labels=("agent-ready",))]
    files = dict(
        board_json=board((31, "In progress", SYNC_BODY), (32, "Backlog", SYNC_BODY)),
        issues_all_json=json.dumps(issues),
    )
    run(running_txt=BUSY, **files)
    first = edits(data)
    assert ("item-31", "o-Done") in first and ("item-32", "o-Ready") in first
    run(
        running_txt=BUSY,
        **dict(files, board_json=board((31, "Done", SYNC_BODY), (32, "Ready", SYNC_BODY))),
    )
    assert edits(data) == first


def test_board_sync_adds_an_issue_missing_from_the_board_to_backlog(stack):
    run, _, _, data, *_ = stack
    run(issues_all_json=json.dumps([issue(40)]))
    assert "--url https://example.test/issues/40" in (data / "adds.txt").read_text()
    assert edits(data) == [("new-item", "o-Backlog")]


def test_board_sync_ignores_closed_issues_missing_from_the_board(stack):
    run, _, _, data, *_ = stack
    run(issues_all_json=json.dumps([issue(40, "CLOSED")]))
    assert not (data / "adds.txt").exists() and edits(data) == []


def test_board_sync_failing_gh_changes_nothing_and_reports_once(stack):
    run, _, inbox, data, *_ = stack
    (data / "sync-down").write_text("")
    files = dict(
        board_json=board((31, "In progress", SYNC_BODY)),
        issues_all_json=json.dumps([issue(31, "CLOSED")]),
    )
    run(**files)
    run(**files)
    assert edits(data) == []
    assert sum("postman | board | FAILED" in m for m in inbox()) == 1
    (data / "sync-down").unlink()
    run(**files)
    assert edits(data) == [("item-31", "o-Done")]
    (data / "sync-down").write_text("")
    run(**files)
    assert sum("postman | board | FAILED" in m for m in inbox()) == 2


def test_board_sync_failed_add_changes_nothing(stack):
    run, _, inbox, data, *_ = stack
    (data / "add-down").write_text("")
    run(issues_all_json=json.dumps([issue(40)]))
    assert edits(data) == []
    assert any("postman | board | FAILED" in m for m in inbox())


def test_done_items_older_than_24_hours_leave_the_panel():
    def done(n, closed):
        node = item_for_panel(n)
        node["content"]["closedAt"] = closed
        return node

    nodes = [done(1, "2026-11-29T11:59:00Z"), done(2, "2026-11-29T12:01:00Z"), done(3, None)]
    payload = {
        "data": {"node": {"field": {"options": [{"name": "Done"}]}, "items": {"nodes": nodes}}}
    }
    raw = json.dumps(payload).replace("'", "''")
    out = run_snapshot(raw)
    assert [i["number"] for c in out["columns"] for i in c["items"]] == [2, 3]


def item_for_panel(n):
    return {
        "status": {"name": "Done"},
        "content": {"number": n, "title": f"t{n}", "url": "https://x", "labels": {"nodes": []}},
    }


def run_snapshot(raw):
    path = AGENTS / "board-snapshot.ps1"
    result = subprocess.run(  # noqa: S603 - fixed argv
        [
            PWSH,
            "-NoProfile",
            "-Command",
            f"& '{path}' -Json '{raw}' -Now '2026-11-30T12:00:00Z'"
            " | ConvertTo-Json -Depth 6 -Compress",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_board_sync_stops_when_a_list_reaches_its_limit(stack):
    run, _, inbox, data, *_ = stack
    rows = [(n, "In progress", SYNC_BODY) for n in range(1, 1001)]
    run(board_json=board(*rows), issues_all_json=json.dumps([issue(1)]))
    assert edits(data) == []
    assert any("postman | board | FAILED" in m for m in inbox())


def test_board_sync_keeps_review_when_the_pr_list_may_be_truncated(stack):
    prs = [pr(number=100 + n, branch=f"claude/issue-{900 + n}") for n in range(20)]
    assert sync(stack, "Review", [issue(31)], prs) == []


def test_board_sync_keeps_a_reopened_done_issue_in_done(stack):
    assert sync(stack, "Done", [issue(31, "OPEN", ("blocked",))]) == []


def test_polling_run_calls_no_graphql_backed_gh_subcommand(stack):
    run, _, _, data, *_ = stack
    run(
        [pr(review="APPROVE", test="PASS"), pr(number=16, head="bbb", branch="claude/issue-14")],
        issues_all_json=json.dumps([issue(31)]),
        view_json="",
    )
    assert not (data / "graphql.txt").exists()
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert (data / "deleted.txt").read_text().split() == ["claude/issue-13"]


def test_failed_merge_does_not_delete_the_branch(stack):
    run, _, _, data, *_ = stack
    (data / "merge-fails").write_text("")
    run([pr(review="APPROVE", test="PASS")])
    assert not (data / "deleted.txt").exists()


def test_pr_listing_failure_stops_the_run_without_messages(stack):
    run, started, inbox, data, *_ = stack
    (data / "gh-down").write_text("")
    run([pr(review="APPROVE", test="PASS")], code=1)
    assert not (data / "merged.txt").exists()
    assert started() == [] and inbox() == []


def test_board_sync_runs_only_when_state_changed(stack):
    run, _, _, data, *_ = stack
    board = board_with_labels([(31, "In progress", SYNC_BODY)], [issue(31, "CLOSED")])
    files = {"board_json": board, "issues_all_json": json.dumps([issue(31, "CLOSED")])}
    run([], **files)
    assert len(edits(data)) == 1
    polls = len((data / "board-polls.txt").read_text().split())
    run([], **files)
    run([], **files)
    assert len(edits(data)) == 1
    assert len((data / "board-polls.txt").read_text().split()) == polls
    files["issues_all_json"] = json.dumps([issue(31, "CLOSED", ("note",))])
    run([], **files)
    assert len(edits(data)) == 2


def test_board_sync_retries_after_a_failed_sync_even_if_nothing_changed(stack):
    run, _, _, data, *_ = stack
    board = board_with_labels([(31, "In progress", SYNC_BODY)], [issue(31, "CLOSED")])
    files = {"board_json": board, "issues_all_json": json.dumps([issue(31, "CLOSED")])}
    (data / "edit-down").write_text("")
    run([], **files)
    assert edits(data) == []
    (data / "edit-down").unlink()
    run([], **files)
    assert len(edits(data)) == 1


def test_start_builder_reads_labels_over_rest(stack):
    _, _, _, data, scripts, _, env = stack
    source = (AGENTS / "start-builder.ps1").read_text()
    launch = source.index("Start-Process")
    (scripts / "start-builder.real.ps1").write_text(
        source[:launch] + f'Set-Content "{data}/wsl-args.txt" $cmd\n'
    )
    (data / "issue.json").write_text(json.dumps({"labels": [{"name": "safety-critical"}]}))
    result = subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(scripts / "start-builder.real.ps1"), "-Issue", "99"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (data / "graphql.txt").exists()
    assert "claude-opus-5-5" in (data / "wsl-args.txt").read_text()
