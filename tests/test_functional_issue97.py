import re

import pytest
from test_ai_job_triggers import _gate, _job, evaluate
from test_pr_gate_functional import HEAD, PARENT, run_gate

OWN = "test: functional coverage for #97\n"
TEST_ACTIONS = ("draft", "done", "skip", "carry", "bot-head", "run")
REVIEW_ACTIONS = ("draft", "done", "carry", "run")


def _t(v, sha=PARENT):
    return f"FUNCTIONAL-TEST: {v}\n<!-- tested-sha: {sha} -->"


def _r(v, sha=PARENT):
    return f"REVIEW: {v}\n<!-- reviewed-sha: {sha} -->"


def _posting_steps(name, marker):
    return [s for s in _job(name)["steps"] if s.get("if") and marker in s.get("run", "")]


def _fires(step, key, action):
    ctx = _gate(**{key: action})
    ctx["cancelled"] = False
    return evaluate(step["if"], ctx)


@pytest.mark.parametrize("action", TEST_ACTIONS)
def test_tester_workflow_posts_at_most_one_verdict_per_gate_decision(action):
    steps = _posting_steps("functional-test", "FUNCTIONAL-TEST") + [
        s
        for s in _job("functional-test")["steps"]
        if "require-test-verdict.sh" in s.get("run", "") and s.get("id") != "check"
    ]
    fired = [s for s in steps if _fires(s, "test_action", action)]
    assert len(fired) == (0 if action in ("draft", "done") else 1)


@pytest.mark.parametrize("action", REVIEW_ACTIONS)
def test_review_workflow_posts_a_carry_only_when_the_gate_says_carry(action):
    steps = _posting_steps("review", "REVIEW:")
    assert [_fires(s, "review_action", action) for s in steps] == [action == "carry"]


@pytest.mark.parametrize(
    "name,kind", [("functional-test", "FUNCTIONAL-TEST"), ("review", "REVIEW")]
)
def test_carried_comment_states_the_gates_reason_and_marks_the_new_head(name, kind):
    step = _posting_steps(name, f"{kind}: ${{{{ steps.gate.outputs.carry_")[0]
    assert "${{ steps.gate.outputs.carry_why }}" in step["run"]
    assert "only merges the base branch" not in step["run"]
    assert re.search(r"(tested|reviewed)-sha: \$\{\{ steps\.gate\.outputs\.head \}\}", step["run"])


@pytest.mark.parametrize("action", TEST_ACTIONS)
def test_evidence_is_uploaded_exactly_when_the_tester_runs(action):
    steps = _job("functional-test")["steps"]
    step = next(s for s in steps if "upload-artifact" in s.get("uses", ""))
    assert step["if"].startswith("always()")
    assert _fires(step, "test_action", action) is (action == "run")


def test_bot_pushed_tests_only_commit_on_an_infra_parent_is_a_bot_head_not_a_carry(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("INFRA")], message=OWN, actor="claude[bot]")
    assert (got["test_action"], got["carry_test"], got["own_head"]) == ("bot-head", "", "false")


def test_untrusted_author_of_a_tests_only_commit_gets_no_carry_of_test_or_review(tmp_path):
    comments = [_t("PASS"), _r("APPROVE")]
    got = run_gate(tmp_path, ["src/a.py"], comments, message=OWN, author="someone")
    assert (got["test_action"], got["review_action"]) == ("run", "run")
    assert (got["carry_test"], got["carry_review"], got["carry_from"]) == ("", "", "")


def test_own_head_with_its_own_review_is_done_not_carried_again(tmp_path):
    comments = [_t("PASS"), _r("APPROVE"), _r("CHANGES-REQUESTED", HEAD)]
    got = run_gate(tmp_path, ["src/a.py"], comments, message=OWN)
    assert (got["test_action"], got["review_action"]) == ("carry", "done")


def test_own_head_with_its_own_test_verdict_is_done(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("FAIL"), _t("PASS", HEAD)], message=OWN)
    assert got["test_action"] == "done"


def test_carry_why_is_empty_when_nothing_is_carried(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], [_t("PASS", HEAD)], write=("src/a.py",))
    assert (got["carry_from"], got["carry_why"]) == ("", "")
