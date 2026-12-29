import json
import subprocess
import time

import pytest
from postman_helpers import (
    HEAD_TIME,
    LATER,
    PWSH,
    human,
    not_stalled,
    pr,
    verdicts,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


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


def test_green_pr_is_merged_and_done_reaches_the_lead(stack):
    run, _, inbox, data, *_ = stack
    run([pr(review="APPROVE", test="PASS")])
    assert (data / "merged.txt").read_text().split() == ["15"]
    view = {"state": "MERGED", "headRefName": "claude/issue-13", "url": "u", "title": "Panel"}
    run([], view_json=json.dumps(view))
    assert inbox() == ["postman | PR #15 | DONE | merged: Panel | u"]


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


def bot_commit(oid, at=LATER):
    return {
        "oid": oid,
        "committedDate": at,
        "authors": [{"login": "github-actions[bot]"}, {"login": "claude"}],
    }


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


def test_stalled_rerun_happens_again_for_a_new_head(stack):
    run, _, _, data, *_ = stack
    run([pr(head="r1", review="APPROVE")])
    run([pr(head="r2", review="APPROVE")])
    assert (data / "rerun.txt").read_text().split() == ["7", "7"]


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


def test_reviewer_fallback_infra_reruns_once_without_builder_or_merge(stack):
    run, started, inbox, data, *_ = stack
    p = pr(head="f4", test="PASS")
    p["comments"].append(
        {
            "createdAt": LATER,
            "body": "REVIEW: INFRA (no verdict)\n<!-- reviewer-fallback-sha: f4 -->",
        }
    )
    run([p])
    run([p])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert started() == []
    assert inbox() == []
    assert not (data / "merged.txt").exists()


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


def rollup_388(p, test="SUCCESS", extra=()):
    def run_(conclusion, started):
        return {
            "name": "feature-docs",
            "workflowName": "Feature docs",
            "status": "COMPLETED",
            "conclusion": conclusion,
            "startedAt": started,
        }

    p["statusCheckRollup"] += [
        run_("CANCELLED", "2026-12-28T22:15:26Z"),
        run_("SUCCESS", "2026-12-28T22:15:30Z"),
        {"context": "review", "state": "SUCCESS"},
        {"context": "functional-test", "state": test},
        *extra,
    ]
    return p


def test_infra_status_and_replaced_cancelled_run_rerun_the_tester_only(stack):
    run, started, inbox, data, *_ = stack
    for _ in range(2):
        run([rollup_388(pr(head="f3", review="APPROVE", test="INFRA"), test="FAILURE")])
    assert (data / "rerun.txt").read_text().split() == ["7"]
    assert started() == [] and inbox() == []
    assert not (data / "merged.txt").exists()


def test_merge_path_accepts_a_replaced_cancelled_run(stack):
    run, started, _, data, *_ = stack
    run([rollup_388(pr(review="APPROVE", test="PASS"))])
    assert (data / "merged.txt").read_text().split() == ["15"]
    assert started() == []


def test_merge_path_refuses_a_cancelled_run_without_a_replacement(stack):
    run, _, _, data, *_ = stack
    lone = {
        "name": "record",
        "workflowName": "Progress GIF",
        "status": "COMPLETED",
        "conclusion": "CANCELLED",
        "startedAt": "2026-12-28T22:15:26Z",
    }
    run([rollup_388(pr(review="APPROVE", test="PASS"), extra=[lone])])
    assert not (data / "merged.txt").exists()
