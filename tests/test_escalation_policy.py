import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "scripts" / "agents"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

NOW = 1_800_000_000
YOUNG = NOW - 60
OLD = NOW - 3600

DECIDE = """
$in = $env:MLC_POLICY_IN | ConvertFrom-Json
$facts = @{}
if ($in.facts) { foreach ($p in $in.facts.PSObject.Properties) { $facts[$p.Name] = $p.Value } }
$common = @{
    State = $in.state; Issue = $in.issue; Facts = $facts; Now = $in.now
    FromBuilder = [bool]$in.fromBuilder; Running = [bool]$in.running
}
$policy = Join-Path $env:MLC_AGENTS "escalation.ps1"
$d = if ($null -ne $in.exitCode) { & $policy -ExitCode $in.exitCode @common }
else { & $policy -Pr $in.pr @common }
$d | ConvertTo-Json -Depth 6 -Compress
"""

COLOUR = """
$checks = $env:MLC_POLICY_IN | ConvertFrom-Json
& (Join-Path $env:MLC_AGENTS "ci-colour.ps1") -Checks $checks
"""
CI_COLOUR = """
$checks = $env:MLC_POLICY_IN | ConvertFrom-Json
& (Join-Path $env:MLC_AGENTS "ci-colour.ps1") -Checks $checks -Workflow CI
"""


def run(script, payload):
    env = {
        "MLC_POLICY_IN": json.dumps(payload),
        "MLC_AGENTS": str(AGENTS),
        "PATH": "",
        "HOME": os.environ["HOME"],
    }
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv, PATH empty so no gh or wsl can run
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def pr(
    checks=("SUCCESS",),
    review=None,
    test=None,
    mergeable="MERGEABLE",
    head="h1",
    head_at=OLD,
    labels=(),
    draft=False,
):
    return {
        "number": 15,
        "head": head,
        "draft": draft,
        "labels": list(labels),
        "mergeable": mergeable,
        "checks": [{"name": "python", "workflowName": "CI", "conclusion": c} for c in checks],
        "review": review,
        "test": test,
        "headAt": head_at,
    }


def decide(
    pr_view=None,
    state=None,
    facts=None,
    exit_code=None,
    from_builder=True,
    running=False,
    issue="13",
):
    payload = {
        "pr": pr_view,
        "exitCode": exit_code,
        "state": state or {"rung": 0, "crashes": 0, "handledHead": ""},
        "facts": facts or {},
        "issue": issue,
        "fromBuilder": from_builder,
        "running": running,
        "now": NOW,
    }
    d = json.loads(run(DECIDE, payload))
    actions = d["actions"] or []
    return d["set"] or {}, actions if isinstance(actions, list) else [actions], d["need"]


def colour(checks):
    return run(COLOUR, checks)


def dos(actions):
    return [a["do"] for a in actions]


@pytest.mark.parametrize(
    "checks, expected",
    [
        ([], "none"),
        (
            [{"conclusion": "SUCCESS"}, {"conclusion": "SKIPPED"}, {"conclusion": "NEUTRAL"}],
            "green",
        ),
        ([{"conclusion": "SUCCESS"}, {"conclusion": "CANCELLED"}], "red"),
        ([{"conclusion": "TIMED_OUT"}], "red"),
        ([{"conclusion": "FAILURE"}, {"status": "IN_PROGRESS", "conclusion": ""}], "red"),
        ([{"conclusion": "STARTUP_FAILURE"}], "red"),
        ([{"conclusion": "SUCCESS"}, {"status": "QUEUED", "conclusion": None}], "running"),
        ([{"status": "IN_PROGRESS", "conclusion": ""}], "running"),
        ([{"state": "PENDING"}, {"conclusion": "SUCCESS"}], "running"),
        ([{"state": "ERROR"}], "red"),
        ([{"state": "SUCCESS"}], "green"),
    ],
)
def test_ci_colour(checks, expected):
    assert colour(checks) == expected


def _ci(conclusion, workflow="CI"):
    return {"name": "python", "workflowName": workflow, "conclusion": conclusion}


@pytest.mark.parametrize(
    "checks, expected",
    [
        ([_ci("SKIPPED"), _ci("SKIPPED"), _ci("SUCCESS", "Progress GIF")], "none"),
        ([_ci("SUCCESS", "Progress GIF")], "none"),
        ([_ci("SUCCESS", "")], "none"),
        ([_ci("SKIPPED"), _ci("SUCCESS")], "green"),
        ([_ci("SKIPPED"), _ci("")], "running"),
        ([_ci("SKIPPED"), _ci("FAILURE", "Progress GIF")], "red"),
    ],
    ids=[
        "draft-runs-only",
        "other-workflow-only",
        "no-workflow-name",
        "ready-run",
        "ci-running",
        "other-red",
    ],
)
def test_merge_colour_needs_a_ci_workflow_check_that_ran(checks, expected):
    assert run(CI_COLOUR, checks) == expected
    assert '-Workflow "CI"' in (AGENTS / "escalation.ps1").read_text()


def test_postman_and_panel_share_the_ci_colour_rule():
    panel = (AGENTS / "write-panel.ps1").read_text()
    postman = (AGENTS / "postman.ps1").read_text()
    policy = (AGENTS / "escalation.ps1").read_text()
    assert '"ci-colour.ps1"' in panel and '"ci-colour.ps1"' in policy
    assert '"escalation.ps1"' in postman
    for text in (panel, postman, policy):
        assert "CANCELLED" not in text and "TIMED_OUT" not in text


def test_policy_and_colour_make_no_gh_or_wsl_calls():
    for name in ("escalation.ps1", "ci-colour.ps1"):
        text = (AGENTS / name).read_text()
        for word in (
            "gh ",
            "wsl",
            "Set-Content",
            "Add-Content",
            "Start-Process",
            "Invoke-",
            "start-builder.ps1",
        ):
            assert word not in text, f"{name} uses {word}"


def test_green_approved_pr_merges():
    _, actions, need = decide(pr(review="APPROVE", test="PASS"))
    assert dos(actions) == ["followup", "merge"] and need is None


def test_skipped_functional_test_still_merges():
    _, actions, _ = decide(pr(review="APPROVE", test="SKIPPED"))
    assert dos(actions) == ["followup", "merge"]


def test_needs_human_label_blocks_the_merge():
    _, actions, _ = decide(
        pr(review="APPROVE", test="PASS", labels=["needs-human"]), facts={"behind": "0"}
    )
    assert "merge" not in dos(actions)


def test_cancelled_check_blocks_the_merge_and_climbs():
    changes, actions, _ = decide(
        pr(checks=("SUCCESS", "CANCELLED"), review="APPROVE", test="PASS"), facts={"behind": "0"}
    )
    assert actions == [{"do": "start-builder", "round": 1}]
    assert changes == {"handledHead": "h1", "rung": 1}


def test_draft_pr_gets_no_action():
    assert decide(pr(checks=("FAILURE",), draft=True)) == ({}, [], None)


@pytest.mark.parametrize("rung, round_", [(0, 1), (1, 2)])
def test_red_builder_pr_climbs_to_a_fix_round(rung, round_):
    changes, actions, _ = decide(
        pr(checks=("FAILURE",)), state={"rung": rung, "handledHead": ""}, facts={"behind": "0"}
    )
    assert actions == [{"do": "start-builder", "round": round_}]
    assert changes == {"handledHead": "h1", "rung": round_}


@pytest.mark.parametrize(
    "rung, ask", [(2, "rung 3: split the issue"), (3, "rung 4: label blocked")]
)
def test_ladder_ends_with_a_message_to_the_lead(rung, ask):
    changes, actions, _ = decide(
        pr(review="CHANGES-REQUESTED", test="PASS"),
        state={"rung": rung, "handledHead": ""},
        facts={"behind": "0"},
    )
    assert dos(actions) == ["message"]
    assert actions[0]["ref"] == "issue #13" and actions[0]["result"] == "FAILED"
    assert actions[0]["reason"].startswith("REVIEW: CHANGES-REQUESTED; " + ask)
    assert changes["rung"] == rung + 1


def test_handled_head_is_not_climbed_twice():
    assert decide(
        pr(checks=("FAILURE",)), state={"rung": 1, "handledHead": "h1"}, facts={"behind": "0"}
    ) == ({}, [], None)


def test_running_builder_is_left_alone():
    assert decide(pr(checks=("FAILURE",)), running=True) == ({}, [], None)


def test_conflict_alone_gets_a_rebase_round_without_climbing():
    changes, actions, need = decide(
        pr(mergeable="CONFLICTING"), state={"rung": 1, "handledHead": ""}
    )
    assert actions == [{"do": "start-builder", "round": 3}]
    assert changes == {"handledHead": "h1"} and need is None


def test_conflict_with_red_ci_climbs():
    changes, actions, _ = decide(pr(checks=("FAILURE",), mergeable="CONFLICTING"))
    assert actions == [{"do": "start-builder", "round": 1}] and changes["rung"] == 1


def test_red_lead_branch_goes_to_the_inbox():
    changes, actions, _ = decide(
        pr(test="FAIL", review="APPROVE"), from_builder=False, issue="pr15", facts={"behind": "0"}
    )
    assert actions == [
        {
            "do": "message",
            "ref": "PR #15",
            "result": "FAILED",
            "reason": "FUNCTIONAL-TEST: FAIL; your branch, fix it yourself",
        }
    ]
    assert "rung" not in changes


def passed_pr(checks=("FAILURE",), test="PASS", **kw):
    return pr(checks=checks, review="APPROVE", test=test, **kw)


@pytest.mark.parametrize("test", ["PASS", "SKIPPED"])
@pytest.mark.parametrize("checks", [("FAILURE",), ()], ids=["red", "no-ci"])
def test_passed_pr_asks_how_far_behind_main_it_is(checks, test):
    assert decide(passed_pr(checks, test)) == ({}, [], "behind")


@pytest.mark.parametrize(
    "review, test",
    [
        ("CHANGES-REQUESTED", "PASS"),
        ("APPROVE", "FAIL"),
        ("CHANGES-REQUESTED", "FAIL"),
        ("APPROVE", "INFRA"),
        ("INFRA", "PASS"),
        ("APPROVE", None),
        (None, "PASS"),
        (None, None),
    ],
)
@pytest.mark.parametrize("checks", [("FAILURE",), ("SUCCESS",), ()], ids=["red", "green", "no-ci"])
def test_pr_without_both_verdicts_passing_is_never_updated(checks, review, test):
    view = pr(checks=checks, review=review, test=test)
    _, actions, need = decide(view, facts={"behind": "3"})
    assert "update-branch" not in dos(actions)
    assert need not in ("behind", "updated")


def test_held_pr_is_not_updated():
    view = passed_pr(("SUCCESS",), labels=["needs-human"])
    assert decide(view, facts={"behind": "3"}) == ({}, [], None)


def test_conflicting_passed_pr_gets_a_rebase_round_not_an_update():
    _, actions, need = decide(
        passed_pr(("SUCCESS",), mergeable="CONFLICTING"), facts={"behind": "3"}
    )
    assert actions == [{"do": "start-builder", "round": 3}] and need is None


def test_green_passed_pr_behind_main_merges_without_an_update():
    _, actions, need = decide(passed_pr(("SUCCESS",)), facts={"behind": "3"})
    assert dos(actions) == ["followup", "merge"] and need is None


def test_branch_behind_main_is_updated_before_a_fix_round():
    changes, actions, need = decide(passed_pr(), facts={"behind": "3\n"})
    assert dos(actions) == ["update-branch"] and need == "updated"
    assert changes == {"updatedHead": "h1"}


def test_successful_update_ends_the_decision():
    assert decide(
        passed_pr(),
        state={"rung": 0, "updatedHead": "h1"},
        facts={"behind": "3", "updated": True},
    ) == ({}, [], None)


def test_failed_update_falls_back_to_a_fix_round():
    _, actions, _ = decide(
        passed_pr(),
        state={"rung": 0, "updatedHead": "h1"},
        facts={"behind": "3", "updated": False},
    )
    assert actions == [{"do": "start-builder", "round": 1}]


@pytest.mark.parametrize("behind", ["0", "", "error"])
def test_branch_not_behind_is_not_updated(behind):
    _, actions, _ = decide(passed_pr(), facts={"behind": behind})
    assert dos(actions) == ["start-builder"]


def test_pending_checks_neither_update_nor_climb():
    assert decide(pr(checks=("",))) == ({}, [], None)


def test_green_without_verdicts_on_a_young_head_asks_for_ai_runs():
    assert decide(pr(head_at=YOUNG)) == ({}, [], "aiRuns")


def test_ai_runs_done_without_verdict_rerun_ci_and_stall():
    changes, actions, _ = decide(
        pr(head_at=YOUNG), facts={"aiRuns": [{"status": "completed"}, {"status": "completed"}]}
    )
    assert dos(actions) == ["rerun-ci", "message"]
    assert actions[1]["reason"] == "CI green but no verdict, CI rerun"
    assert changes == {"rerunHead": "h1"}


def test_ai_runs_still_going_wait():
    assert decide(
        pr(head_at=YOUNG), facts={"aiRuns": [{"status": "completed"}, {"status": "in_progress"}]}
    ) == ({}, [], None)


def test_old_head_without_verdict_stalls_once_per_head():
    changes, actions, _ = decide(pr(), facts={"aiRuns": []})
    assert dos(actions) == ["rerun-ci", "message"] and changes == {"rerunHead": "h1"}
    assert decide(pr(), state={"rung": 0, "rerunHead": "h1"}) == ({}, [], None)


def green_at(seconds_ago, head_at=OLD, **kwargs):
    view = pr(head_at=head_at, **kwargs)
    done = datetime.fromtimestamp(NOW - seconds_ago, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    view["checks"][0]["completedAt"] = done
    return view


@pytest.mark.parametrize("status", ["queued", "in_progress", "waiting", "pending", "unknown"])
@pytest.mark.parametrize("green_for", [30, 3600])
def test_running_ai_jobs_on_an_old_commit_are_never_rerun(status, green_for):
    view = green_at(green_for, head_at=NOW - 7200)
    assert decide(view) == ({}, [], "aiRuns")
    facts = {"aiRuns": [{"status": "completed"}, {"status": status}]}
    stalls = status == "unknown" and green_for > 1800
    changes, actions, need = decide(view, facts=facts)
    assert need is None and dos(actions) == (["message"] if stalls else [])
    assert changes == ({"unknownHead": "h1"} if stalls else {})


@pytest.mark.parametrize("runs", [[], [{"status": "completed"}]], ids=["none", "one-done"])
def test_wait_for_a_missing_verdict_counts_from_ci_green(runs):
    facts = {"aiRuns": runs}
    assert decide(green_at(1700, head_at=NOW - 7200), facts=facts) == ({}, [], None)
    changes, actions, _ = decide(green_at(1900, head_at=NOW - 7200), facts=facts)
    assert dos(actions) == ["rerun-ci", "message"] and changes == {"rerunHead": "h1"}


def test_ci_green_time_is_the_newest_ci_job():
    view = green_at(3600)
    view["checks"].append(green_at(60)["checks"][0])
    view["checks"].append({**green_at(3600)["checks"][0], "workflowName": "Feature docs"})
    assert decide(view, facts={"aiRuns": []}) == ({}, [], None)


def test_no_ci_on_an_old_head_stalls_once():
    changes, actions, _ = decide(pr(checks=()), facts={"behind": "0"})
    assert actions == [
        {
            "do": "message",
            "ref": "PR #15",
            "result": "STALLED",
            "reason": "no CI run 30 min after the head",
        }
    ]
    assert changes == {"noCiHead": "h1"}


def test_infra_verdict_reruns_the_tester_then_stalls_after_30_min():
    changes, actions, _ = decide(pr(review="APPROVE", test="INFRA"), facts={"behind": "0"})
    assert dos(actions) == ["rerun-tester"] and changes == {"infraHead": "h1", "infraAt": NOW}
    state = {"rung": 0, "infraHead": "h1", "infraAt": NOW - 1700}
    assert decide(pr(review="APPROVE", test="INFRA"), state=state, facts={"behind": "0"}) == (
        {},
        [],
        None,
    )
    state["infraAt"] = NOW - 1900
    changes, actions, _ = decide(
        pr(review="APPROVE", test="INFRA"), state=state, facts={"behind": "0"}
    )
    assert actions[0]["reason"] == "tester rerun gave no verdict 30 min later" and changes == {
        "rerunHead": "h1"
    }


@pytest.mark.parametrize(
    "test, rerun, who",
    [
        ("PASS", "rerun-ci", "reviewer"),
        (None, "rerun-ci", "reviewer"),
        ("INFRA", "rerun-tester", "tester and reviewer"),
    ],
)
def test_review_infra_reruns_once_then_stalls_without_a_builder(test, rerun, who):
    view = pr(review="INFRA", test=test)
    changes, actions, _ = decide(view, facts={"behind": "0", "aiRuns": []})
    assert dos(actions) == [rerun] and changes == {"infraHead": "h1", "infraAt": NOW}
    state = {"rung": 0, "infraHead": "h1", "infraAt": NOW - 1700}
    assert decide(view, state=state, facts={"behind": "0"}) == ({}, [], None)
    state["infraAt"] = NOW - 1900
    changes, actions, _ = decide(view, state=state, facts={"behind": "0"})
    assert dos(actions) == ["message"] and changes == {"rerunHead": "h1"}
    assert actions[0]["reason"] == f"{who} rerun gave no verdict 30 min later"
    state["rerunHead"] = "h1"
    assert decide(view, state=state, facts={"behind": "0"}) == ({}, [], None)


@pytest.mark.parametrize(
    "review,test,rerun",
    [("INFRA", None, "rerun-ci"), (None, "INFRA", "rerun-tester")],
    ids=["tester-running", "reviewer-running"],
)
def test_infra_rerun_waits_for_the_other_ai_job(review, test, rerun):
    view = pr(review=review, test=test)
    assert decide(view) == ({}, [], "aiRuns")
    for status in ("queued", "in_progress", "unknown"):
        runs = [{"status": "completed"}, {"status": status}]
        changes, actions, need = decide(view, facts={"aiRuns": runs})
        assert "infraAt" not in changes and "rerun-ci" not in dos(actions) and need is None
        assert "rerun-tester" not in dos(actions)
    done = {"aiRuns": [{"status": "completed"}, {"status": "completed"}]}
    changes, actions, _ = decide(view, facts=done)
    assert dos(actions) == [rerun] and changes == {"infraHead": "h1", "infraAt": NOW}


@pytest.mark.parametrize("review", [None, "INFRA"], ids=["no-verdict", "infra"])
def test_unlisted_ai_runs_stall_once_30_min_after_ci_green(review):
    view = green_at(1900, review=review)
    facts = {"aiRuns": [{"status": "unknown"}, {"status": "unknown"}]}
    changes, actions, _ = decide(view, facts=facts)
    assert dos(actions) == ["message"] and changes == {"unknownHead": "h1"}
    assert actions[0]["result"] == "STALLED"
    assert decide(view, state={"rung": 0, "unknownHead": "h1"}, facts=facts) == ({}, [], None)
    assert decide(green_at(1700, review=review), facts=facts) == ({}, [], None)


def test_review_infra_beside_a_failed_test_still_climbs_for_the_failure():
    _, actions, _ = decide(pr(review="INFRA", test="FAIL"), facts={"behind": "0"})
    assert actions == [{"do": "start-builder", "round": 1}]


def test_invalid_verdict_stalls_once_and_never_merges():
    changes, actions, _ = decide(pr(review="APPROVE", test="INVALID"))
    assert dos(actions) == ["message"] and changes == {"invalidHead": "h1"}
    assert decide(pr(review="APPROVE", test="INVALID"), state={"invalidHead": "h1"}) == (
        {},
        [],
        None,
    )


def test_clean_exit_is_finished_and_resets_crashes():
    assert decide(exit_code="0", state={"rung": 1, "crashes": 1}) == (
        {"crashes": 0},
        [{"do": "finished"}],
        None,
    )


@pytest.mark.parametrize("rung, round_", [(0, 0), (1, 1), (3, 2)])
def test_first_crash_gets_one_free_restart_in_the_same_round(rung, round_):
    changes, actions, _ = decide(exit_code="1", state={"rung": rung, "crashes": 0})
    assert actions == [{"do": "start-builder", "round": round_}] and changes == {"crashes": 1}


def test_second_crash_climbs_the_ladder():
    changes, actions, _ = decide(exit_code="-1", state={"rung": 0, "crashes": 1})
    assert actions == [{"do": "start-builder", "round": 1}]
    assert changes == {"crashes": 0, "rung": 1}
    _, actions, _ = decide(exit_code="2", state={"rung": 2, "crashes": 1})
    assert actions[0]["reason"].startswith("builder crashed twice (exit 2); rung 3")


def _run(name, workflow, conclusion, started="2026-12-28T22:15:28Z", status="COMPLETED"):
    return {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": workflow,
        "status": status,
        "conclusion": conclusion,
        "startedAt": started,
    }


def _status(context, state):
    return {"__typename": "StatusContext", "context": context, "state": state}


def rollup_388(*extra, review="SUCCESS", test="SUCCESS"):
    return [
        _run("python", "CI", "SUCCESS"),
        _run("feature-docs", "Feature docs", "CANCELLED", "2026-12-28T22:15:26Z"),
        _run("feature-docs", "Feature docs", "SUCCESS", "2026-12-28T22:15:30Z"),
        _status("review", review),
        _status("functional-test", test),
        *extra,
    ]


@pytest.mark.parametrize(
    "review, test, who, rerun",
    [
        ("APPROVE", "INFRA", "tester", "rerun-tester"),
        ("INFRA", "PASS", "reviewer", "rerun-ci"),
    ],
)
def test_infra_failure_status_reruns_once_then_stalls(review, test, who, rerun):
    view = pr(review=review, test=test)
    view["checks"] = rollup_388(
        review="FAILURE" if review == "INFRA" else "SUCCESS",
        test="FAILURE" if test == "INFRA" else "SUCCESS",
    )
    changes, actions, _ = decide(view, facts={"behind": "0"})
    assert dos(actions) == [rerun] and changes == {"infraHead": "h1", "infraAt": NOW}
    state = {"rung": 0, "infraHead": "h1", "infraAt": NOW - 1900}
    changes, actions, _ = decide(view, state=state, facts={"behind": "0"})
    assert dos(actions) == ["message"] and actions[0]["result"] == "STALLED"
    assert actions[0]["reason"] == f"{who} rerun gave no verdict 30 min later"


def test_replaced_cancelled_run_starts_no_fix_round_and_merges():
    view = pr(review="APPROVE", test="PASS")
    view["checks"] = rollup_388()
    _, actions, _ = decide(view, facts={"behind": "0"})
    assert dos(actions) == ["followup", "merge"]
    view["review"] = view["test"] = None
    view["headAt"] = YOUNG
    assert decide(view) == ({}, [], "aiRuns")


def test_pending_verdict_status_does_not_hide_a_missing_verdict():
    assert colour(rollup_388(review="PENDING", test="PENDING")) == "green"


@pytest.mark.parametrize(
    "checks, expected",
    [
        (rollup_388(), "green"),
        (rollup_388(_run("record", "Progress GIF", "CANCELLED")), "red"),
        (rollup_388(_run("record", "Progress GIF", "FAILURE")), "red"),
        (rollup_388(_status("other/check", "FAILURE")), "red"),
        (
            [
                _run("x", "W", "SUCCESS", "2026-12-28T22:00:00Z"),
                _run("x", "W", "CANCELLED", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED", "2026-12-28T22:00:00Z"),
                _run("x", "W", "CANCELLED", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED", "2026-12-28T22:00:00Z"),
                _run("x", "Other", "SUCCESS", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED", "2026-12-28T22:00:00Z"),
                _run("y", "W", "SUCCESS", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED", "2026-12-28T22:00:00Z"),
                _run("x", "W", "SKIPPED", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED", "2026-12-28T22:00:00Z"),
                _run("x", "W", "FAILURE", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("x", "W", "CANCELLED"),
                _run("x", "W", "", "0001-01-01T00:00:00Z", status="QUEUED"),
            ],
            "running",
        ),
        (
            [
                {"name": "x", "workflowName": "W", "conclusion": "CANCELLED"},
                {"name": "x", "workflowName": "W", "conclusion": "SUCCESS"},
            ],
            "red",
        ),
        (
            [
                _run("python", "CI", "FAILURE", "2026-12-28T22:00:00Z"),
                _run("python", "CI", "SUCCESS", "2026-12-28T22:10:00Z"),
            ],
            "green",
        ),
        (
            [
                _run("python", "CI", "FAILURE", "2026-12-28T22:00:00Z"),
                _run("python", "CI", "", "2026-12-28T22:10:00Z", status="IN_PROGRESS"),
            ],
            "running",
        ),
        (
            [
                _run("python", "CI", "SUCCESS", "2026-12-28T22:00:00Z"),
                _run("python", "CI", "FAILURE", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("python", "CI", "FAILURE", "2026-12-28T22:00:00Z"),
                _run("python", "CI", "FAILURE", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
        (
            [
                _run("python", "CI", "FAILURE", "2026-12-28T22:00:00Z"),
                _run("python", "Other", "SUCCESS", "2026-12-28T22:10:00Z"),
            ],
            "red",
        ),
    ],
    ids=[
        "388",
        "cancelled-alone",
        "failed-other-workflow",
        "other-status",
        "cancelled-is-newest",
        "both-cancelled",
        "other-workflow-same-job",
        "other-job",
        "replaced-by-skipped",
        "replacement-failed",
        "replacement-queued",
        "no-start-times",
        "failure-replaced",
        "failure-replacement-running",
        "failure-is-newest",
        "both-failed",
        "failure-other-workflow",
    ],
)
def test_ci_colour_of_a_rollup(checks, expected):
    assert colour(checks) == expected
