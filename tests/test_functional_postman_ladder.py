import json
import time

import pytest
from postman_helpers import (
    PWSH,
    human,
    not_stalled,
    pr,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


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


def test_closed_unmerged_pr_reaches_the_lead_as_failed_and_resets_the_ladder(stack):
    run, started, inbox, *_ = stack
    run([pr(head="c1", checks="FAILURE")])
    assert started() == ["13 1"]
    view = {"state": "CLOSED", "headRefName": "claude/issue-13", "url": "u", "title": "Panel"}
    run([], view_json=json.dumps(view))
    assert inbox() == ["postman | PR #15 | FAILED | closed: Panel | u"]
    run([pr(number=20, head="d1", checks="FAILURE")])
    assert started() == ["13 1", "13 1"]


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


def test_red_ci_on_a_branch_behind_main_is_updated_not_sent_to_a_fix_round(stack):
    run, started, inbox, data, *_ = stack
    run([pr(head="u1", checks="FAILURE", review="APPROVE", test="PASS")], annotations_txt="3")
    assert (data / "updated.txt").read_text().split() == ["15"]
    assert started() == []
    assert inbox() == []


@pytest.mark.parametrize(
    "review, test", [("APPROVE", "FAIL"), ("CHANGES-REQUESTED", "PASS"), (None, None)]
)
def test_pr_behind_main_without_passing_verdicts_is_not_updated(stack, review, test):
    run, started, _, data, *_ = stack
    run([pr(head="n1", checks="FAILURE", review=review, test=test)], annotations_txt="3")
    assert not (data / "updated.txt").exists()
    assert started() == ["13 1"]


def test_red_ci_on_an_up_to_date_branch_still_gets_a_fix_round(stack):
    run, started, _, data, *_ = stack
    run([pr(head="u1", checks="FAILURE")], annotations_txt="0")
    assert not (data / "updated.txt").exists()
    assert started() != []


def test_failed_branch_update_falls_back_to_a_fix_round(stack):
    run, started, _, data, *_ = stack
    (data / "update-fails").write_text("")
    run([pr(head="u1", checks="FAILURE", review="APPROVE", test="PASS")], annotations_txt="3")
    assert started() != []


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


def test_stall_timer_is_timezone_independent(stack):
    run, _, _, data, _, _, env = stack
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        env["TZ"] = tz
        p = pr(head=f"tz{tz[-3:]}", review="APPROVE")
        p["commits"] = [human(p["headRefOid"], at=recent)]
        run([p])
    assert not (data / "rerun.txt").exists()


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


def test_failed_followup_is_reported_and_merge_still_runs(stack):
    run, started, inbox, data, scripts, *_ = stack
    (scripts / "followup-issue.py").write_text("raise SystemExit(1)\n")
    run([pr(branch="claude/issue-13", review="APPROVE", test="PASS")])
    assert (data / "merged.txt").exists()
    assert (
        "postman | PR #15 | FAILED | follow-up issue not created | https://example.test/pull/15"
        in inbox()
    )


def test_failed_followup_keeps_the_error_line_of_gh(stack):
    run, _, _, data, scripts, *_ = stack
    (scripts / "followup-issue.py").write_text(
        'import sys\nprint("gh: API rate limit exceeded (HTTP 403)", file=sys.stderr)\n'
        "raise SystemExit(1)\n"
    )
    run([pr(branch="claude/issue-13", review="APPROVE", test="PASS")])
    [log] = data.parent.rglob("followup.log")
    assert "PR #15 gh: API rate limit exceeded (HTTP 403)" in log.read_text(encoding="utf-8-sig")
