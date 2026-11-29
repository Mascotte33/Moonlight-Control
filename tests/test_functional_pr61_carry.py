import pytest
from git_commit_repo import make_main_merge
from test_pr_gate_functional import PARENT, run_gate


def _r(v):
    return f"REVIEW: {v}\n<!-- reviewed-sha: {PARENT} -->"


def _t(v):
    return f"FUNCTIONAL-TEST: {v}\n<!-- tested-sha: {PARENT} -->"


@pytest.mark.parametrize(
    "comments,review,test",
    [
        ([_r("CHANGES-REQUESTED"), _t("FAIL")], "CHANGES-REQUESTED", "FAIL"),
        ([_r("APPROVE"), _t("SKIPPED")], "APPROVE", "SKIPPED"),
        ([_r("CHANGES-REQUESTED"), _r("APPROVE"), _t("PASS"), _t("FAIL")], "APPROVE", "FAIL"),
    ],
    ids=["fail-stays-fail", "skipped", "latest-wins"],
)
def test_merge_of_main_carries_the_latest_verdict_unchanged(tmp_path, comments, review, test):
    got = run_gate(tmp_path, ["src/a.py"], comments, made=make_main_merge(tmp_path))
    assert (got["carry_review"], got["carry_test"]) == (review, test)


def test_review_only_on_own_head_leaves_the_tester_to_run(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_r("APPROVE")], made=make_main_merge(tmp_path))
    assert got["carry_review"] == "APPROVE"
    assert got["carry_test"] == ""


def test_merge_of_main_without_any_verdict_on_own_head_carries_nothing(tmp_path):
    other = "b" * 40
    comments = [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {other} -->"]
    got = run_gate(tmp_path, ["src/a.py"], comments, made=make_main_merge(tmp_path))
    assert got["carry_from"] == PARENT
    assert got["carry_test"] == ""
    assert got["carry_review"] == ""


def test_carry_comment_naming_own_head_in_prose_is_not_a_verdict_for_it(tmp_path):
    comments = [
        f"FUNCTIONAL-TEST: PASS (carried over from {PARENT})\n<!-- tested-sha: {'c' * 40} -->"
    ]
    got = run_gate(tmp_path, ["src/a.py"], comments, made=make_main_merge(tmp_path))
    assert got["carry_test"] == ""
