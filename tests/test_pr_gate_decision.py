import pytest
from git_commit_repo import make_main_merge
from test_pr_gate_functional import HEAD, PARENT, run_gate

OWN = "test: functional coverage for #97\n"
OTHER = "2" * 40


def _t(v, sha=PARENT):
    return f"FUNCTIONAL-TEST: {v}\n<!-- tested-sha: {sha} -->"


def _r(v, sha=PARENT):
    return f"REVIEW: {v}\n<!-- reviewed-sha: {sha} -->"


def _actions(got):
    return got["test_action"], got["review_action"]


def test_new_code_head_runs_both_agents(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS"), _r("APPROVE")], write=("src/a.py",))
    assert _actions(got) == ("agent", "agent")
    assert (got["carry_test"], got["carry_review"], got["carry_why"]) == ("", "", "")


def test_draft_runs_nothing_even_with_a_carry(tmp_path):
    comments = [_t("PASS"), _r("APPROVE")]
    got = run_gate(tmp_path, ["src/a.py"], comments, draft=True, made=make_main_merge(tmp_path))
    assert _actions(got) == ("none", "none")
    assert (got["draft"], got["carry_test"]) == ("true", "PASS")


@pytest.mark.parametrize(
    "run_sha,jobs",
    [(HEAD, ("skipped", "skipped")), (OTHER, ("success",)), ("", ())],
    ids=["draft-run-all-skipped", "older-head", "no-run"],
)
def test_no_green_ci_for_the_head_runs_nothing_even_with_a_carry_or_docs_only(
    tmp_path, run_sha, jobs
):
    (tmp_path / "m").mkdir()
    (tmp_path / "d").mkdir()
    comments = [_t("PASS"), _r("APPROVE")]
    merged = run_gate(
        tmp_path / "m",
        ["src/a.py"],
        comments,
        made=make_main_merge(tmp_path),
        run_sha=run_sha,
        jobs=jobs,
    )
    docs = run_gate(tmp_path / "d", ["docs/plan.md"], run_sha=run_sha, jobs=jobs)
    assert _actions(merged) == _actions(docs) == ("none", "none")


def test_verdicts_for_the_head_are_done(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("FAIL", HEAD), _r("APPROVE", HEAD)])
    assert _actions(got) == ("none", "none")
    assert (got["tested"], got["reviewed"]) == ("true", "true")


def test_docs_only_pr_skips_the_tester_and_still_reviews(tmp_path):
    got = run_gate(tmp_path, ["docs/plan.md"], [_t("PASS")], message=OWN)
    assert _actions(got) == ("skip", "agent")


@pytest.mark.parametrize(
    "comments,test,review",
    [
        ([_t("PASS"), _r("APPROVE")], "PASS", "APPROVE"),
        ([_t("FAIL"), _r("CHANGES-REQUESTED")], "FAIL", "CHANGES-REQUESTED"),
        ([_t("SKIPPED")], "SKIPPED", ""),
    ],
    ids=["pass", "fail-stays-fail", "test-only"],
)
def test_patch_id_carry_over_on_a_merge_of_main(tmp_path, comments, test, review):
    got = run_gate(tmp_path, ["src/a.py"], comments, made=make_main_merge(tmp_path))
    assert (got["carry_test"], got["carry_review"], got["carry_from"]) == (test, review, PARENT)
    assert got["test_action"] == "carry"
    assert got["review_action"] == ("carry" if review else "agent")
    assert "only merges the base branch" in got["carry_why"]


def test_merge_that_changes_the_patch_runs_both_agents(tmp_path):
    made = make_main_merge(tmp_path, edit_merge=True)
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS"), _r("APPROVE")], made=made)
    assert _actions(got) == ("agent", "agent")


@pytest.mark.parametrize("verdict", ["PASS", "FAIL"])
def test_own_head_carries_the_parents_test_and_review(tmp_path, verdict):
    comments = [_t(verdict), _t("FAIL" if verdict == "PASS" else "PASS", OTHER), _r("APPROVE")]
    got = run_gate(tmp_path, ["src/a.py"], comments, message=OWN)
    assert _actions(got) == ("carry", "carry")
    assert (got["carry_test"], got["carry_review"], got["carry_from"]) == (
        verdict,
        "APPROVE",
        PARENT,
    )
    assert got["carry_why"] == "the head only adds the tester's own tests"


def test_own_head_without_a_parent_review_still_runs_the_reviewer(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS"), _r("APPROVE", OTHER)], message=OWN)
    assert _actions(got) == ("carry", "agent")


def test_own_head_ignores_an_invalid_parent_review(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS"), _r("REQUEST_CHANGES")], message=OWN)
    assert _actions(got) == ("carry", "agent")


@pytest.mark.parametrize(
    "comments",
    [
        [_t("PASS", OTHER)],
        [("Mascotte33", _t("PASS"))],
        [_r("APPROVE")],
        [_t("SKIPPED")],
    ],
    ids=["other-sha-pass", "untrusted-parent-pass", "no-verdict", "skipped-parent"],
)
def test_own_head_without_a_trusted_parent_verdict_is_tested_not_carried(tmp_path, comments):
    got = run_gate(tmp_path, ["src/a.py"], comments, message=OWN)
    assert got["test_action"] == "agent"
    assert got["carry_test"] == ""


@pytest.mark.parametrize("actor", ["claude[bot]", "github-actions[bot]"])
def test_bot_head_that_is_not_the_testers_own_commit(tmp_path, actor):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS")], write=("src/a.py",), actor=actor)
    assert _actions(got) == ("fallback", "agent")


def test_bot_merge_of_main_with_unchanged_patch_is_carried_not_failed(tmp_path):
    made = make_main_merge(tmp_path)
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS")], made=made, actor="claude[bot]")
    assert got["test_action"] == "carry"


def test_testers_own_commit_pushed_by_a_bot_is_carried_not_failed(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS")], message=OWN, actor="claude[bot]")
    assert got["test_action"] == "carry"
