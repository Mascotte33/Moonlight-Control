import pytest
from git_commit_repo import make_rebase, make_rebase_via_origin
from test_pr_gate_functional import PARENT, run_gate

JUDGED = [
    f"REVIEW: APPROVE\n<!-- reviewed-sha: {PARENT} -->",
    f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->",
]


def test_rebase_without_patch_change_carries_both_verdicts(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], JUDGED, made=make_rebase(tmp_path))
    assert got["carry_from"] == PARENT
    assert got["carry_review"] == "APPROVE"
    assert got["carry_test"] == "PASS"
    assert got["review_action"] == "carry"
    assert got["test_action"] == "carry"


@pytest.mark.parametrize(
    "kwargs",
    [{"change_patch": True}, {"extra_commit": True}],
    ids=["changed-hunk", "added-commit"],
)
def test_rebase_with_any_change_carries_nothing(tmp_path, kwargs):
    got = run_gate(tmp_path, ["src/a.py"], JUDGED, made=make_rebase(tmp_path, **kwargs))
    assert got["carry_review"] == ""
    assert got["carry_test"] == ""
    assert got["review_action"] == "agent"


def test_rebase_carry_ignores_untrusted_verdicts(tmp_path):
    comments = [("Mascotte33", c) for c in JUDGED]
    got = run_gate(tmp_path, ["src/a.py"], comments, made=make_rebase(tmp_path))
    assert got["carry_review"] == ""


def test_rebase_with_unknown_old_head_falls_through_to_agent(tmp_path):
    repo, _, head = make_rebase(tmp_path)
    got = run_gate(tmp_path, ["src/a.py"], JUDGED, made=(repo, "f" * 40, head))
    assert got["carry_review"] == ""
    assert got["carry_test"] == ""
    assert got["review_action"] == "agent"


def test_rebase_force_pushed_over_old_head_is_fetched_from_origin(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], JUDGED, made=make_rebase_via_origin(tmp_path))
    assert got["carry_review"] == "APPROVE"
    assert got["carry_test"] == "PASS"
    assert got["review_action"] == "carry"


def test_rebase_with_old_head_pruned_from_origin_falls_through_to_agent(tmp_path):
    got = run_gate(
        tmp_path,
        ["src/a.py"],
        JUDGED,
        made=make_rebase_via_origin(tmp_path, old_available=False),
    )
    assert got["carry_review"] == ""
    assert got["review_action"] == "agent"


def test_rebase_dropping_a_commit_carries_nothing(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], JUDGED, made=make_rebase(tmp_path, drop_commit=True))
    assert got["carry_review"] == ""
    assert got["review_action"] == "agent"
