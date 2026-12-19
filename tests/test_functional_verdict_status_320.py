import pytest
from test_pr_gate_functional import OWN, PARENT, run_gate
from test_verdict_status import CI, HEAD, _status_step, posted, set_status, status_after
from workflow_steps import fires


@pytest.mark.parametrize(
    "parent_verdicts,test_state,review_state",
    [
        (["FUNCTIONAL-TEST: PASS", "REVIEW: APPROVE"], "success", "success"),
        (["FUNCTIONAL-TEST: FAIL", "REVIEW: CHANGES-REQUESTED"], "failure", "failure"),
    ],
    ids=["pass-approve", "fail-changes"],
)
def test_testers_own_commit_gets_the_parents_statuses(
    tmp_path, parent_verdicts, test_state, review_state
):
    comments = [
        f"{parent_verdicts[0]}\n<!-- tested-sha: {PARENT} -->",
        f"{parent_verdicts[1]}\n<!-- reviewed-sha: {PARENT} -->",
    ]
    gate_dir = tmp_path / "gate"
    gate_dir.mkdir()
    got = run_gate(gate_dir, ["src/a.py"], comments, message=OWN, actor="claude[bot]")
    assert got["own_head"] == "true"
    assert (got["test_action"], got["review_action"]) == ("carry", "carry")
    assert fires(_status_step("functional-test"), "test_action", got["test_action"])
    assert fires(_status_step("review"), "review_action", got["review_action"])
    for kind, value, context, state in (
        ("test", got["carry_test"], "functional-test", test_state),
        ("review", got["carry_review"], "review", review_state),
    ):
        out = tmp_path / kind
        out.mkdir()
        done, lines = set_status(out, kind, got["head"], value)
        assert done.returncode == 0, done.stderr
        path, fields = posted(lines)
        assert path == f"repos/o/r/statuses/{got['head']}"
        assert path != f"repos/o/r/statuses/{PARENT}"
        assert (fields["context"], fields["state"]) == (context, state)


@pytest.mark.parametrize(
    "order,state",
    [(["FAIL", "PASS"], "success"), (["PASS", "FAIL"], "failure")],
    ids=["fail-then-pass", "pass-then-fail"],
)
@pytest.mark.parametrize("outcome", ["check", "success"])
def test_test_status_follows_the_latest_verdict_for_the_head_like_the_gate(
    tmp_path, monkeypatch, order, state, outcome
):
    comments = [f"FUNCTIONAL-TEST: {v}\n<!-- tested-sha: {HEAD} -->" for v in order]
    gate_dir = tmp_path / "gate"
    gate_dir.mkdir()
    gate = run_gate(gate_dir, ["src/a.py"], comments)
    assert gate["tested"] == "true"
    assert status_after(tmp_path, monkeypatch, comments, outcome) == ("functional-test", state)


@pytest.mark.parametrize(
    "order,state",
    [(["CHANGES-REQUESTED", "APPROVE"], "success"), (["APPROVE", "CHANGES-REQUESTED"], "failure")],
    ids=["changes-then-approve", "approve-then-changes"],
)
def test_review_status_follows_the_latest_verdict_for_the_head(tmp_path, monkeypatch, order, state):
    comments = [f"REVIEW: {v}\n<!-- reviewed-sha: {HEAD} -->" for v in order]
    script = CI / "require-review-verdict.sh"
    assert status_after(tmp_path, monkeypatch, comments, "check", script=script) == (
        "review",
        state,
    )


@pytest.mark.parametrize(
    "comments",
    [
        [f"FUNCTIONAL-TEST: PASS\n<!-- tester-fallback-sha: {HEAD} -->"],
        [f"FUNCTIONAL-TEST: PASS (carried)\n<!-- tested-sha: {'1' * 40} -->"],
        [("someone", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->")],
    ],
    ids=["fallback-marker", "other-head", "untrusted"],
)
@pytest.mark.parametrize("outcome", ["check", "failure", "bot-head"])
def test_no_pass_for_the_head_never_sets_success(tmp_path, monkeypatch, comments, outcome):
    got = status_after(tmp_path, monkeypatch, comments, outcome)
    assert got is not None
    assert got[0] == "functional-test"
    assert got[1] in ("pending", "failure")
    if outcome != "check":
        assert got[1] == "failure"


@pytest.mark.parametrize(
    "kind,value",
    [("test", "CHANGES-REQUESTED"), ("review", "CHANGES-REQUESTED"), ("test", "SKIPPED")],
)
def test_status_description_fits_githubs_limit(tmp_path, kind, value):
    done, lines = set_status(tmp_path, kind, HEAD, value, GITHUB_RUN_ID="1")
    assert done.returncode == 0, done.stderr
    assert len(posted(lines)[1]["description"]) <= 140
