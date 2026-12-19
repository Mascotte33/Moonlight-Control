import pytest
from test_escalation_policy import OLD, YOUNG, decide, dos
from test_pr_gate_functional import HEAD, run_gate

NO_CI = "no CI run 30 min after the head"


def _view(checks, head_at=OLD, review="APPROVE", test="PASS"):
    return {
        "number": 15,
        "head": "h1",
        "draft": False,
        "labels": [],
        "mergeable": "MERGEABLE",
        "checks": [{"name": n, "workflowName": w, "conclusion": c} for n, w, c in checks],
        "review": review,
        "test": test,
        "headAt": head_at,
    }


def _messages(actions):
    return [(a["result"], a["reason"]) for a in actions if a["do"] == "message"]


@pytest.mark.parametrize(
    "checks",
    [
        [("python", "CI", "SKIPPED"), ("ansible", "CI", "SKIPPED"), ("smoke", "CI", "SKIPPED")],
        [("python", "CI", "SKIPPED"), ("gif", "Progress GIF", "SUCCESS")],
        [("python", "", "SUCCESS")],
    ],
    ids=["skipped-draft-run", "other-workflow-green", "unnamed-check"],
)
def test_carried_verdicts_never_merge_without_a_ci_run(checks):
    _, actions, _ = decide(_view(checks), facts={"behind": "0"})
    assert "merge" not in dos(actions)


def test_old_head_without_ci_run_stalls_once():
    checks = [("python", "CI", "SKIPPED")]
    st, actions, _ = decide(_view(checks, review=None, test=None), facts={"behind": "0"})
    assert _messages(actions) == [("STALLED", NO_CI)]
    assert st["noCiHead"] == "h1"
    _, again, _ = decide(
        _view(checks, review=None, test=None),
        state={"rung": 0, "crashes": 0, "handledHead": "", "noCiHead": "h1"},
        facts={"behind": "0"},
    )
    assert _messages(again) == []


def test_young_head_without_ci_run_does_not_stall_yet():
    checks = [("python", "CI", "SKIPPED")]
    st, actions, _ = decide(
        _view(checks, head_at=YOUNG, review=None, test=None), facts={"behind": "0"}
    )
    assert "message" not in dos(actions)
    assert not st.get("noCiHead")


def test_ci_pending_beside_skipped_draft_run_is_not_reported_as_no_ci():
    checks = [("python", "CI", "SKIPPED"), ("python", "CI", "")]
    st, actions, _ = decide(_view(checks, review=None, test=None), facts={"behind": "0"})
    assert "merge" not in dos(actions)
    assert "message" not in dos(actions)
    assert not st.get("noCiHead")


def test_ready_run_green_with_verdicts_merges():
    checks = [("python", "CI", "SKIPPED"), ("python", "CI", "SUCCESS")]
    _, actions, _ = decide(_view(checks), facts={"behind": "0"})
    assert dos(actions) == ["followup", "merge"]


def test_docs_only_head_without_green_ci_gets_no_skipped_verdict(tmp_path):
    got = run_gate(tmp_path, ["docs/x.md"], write=("docs/x.md",), jobs=("skipped",))
    assert got["ci_green"] == "false"
    assert (got["test_action"], got["review_action"]) == ("none", "none")


def test_docs_only_head_with_green_ci_is_skipped(tmp_path):
    got = run_gate(tmp_path, ["docs/x.md"], write=("docs/x.md",), run_sha=HEAD)
    assert got["ci_green"] == "true"
    assert got["test_action"] == "skip"


def test_failed_ci_run_for_the_head_is_not_green(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], jobs=("failure", "skipped", "cancelled"))
    assert got["ci_green"] == "false"
    assert (got["test_action"], got["review_action"]) == ("none", "none")
