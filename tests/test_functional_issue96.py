import re

import pytest
from git_commit_repo import make_main_merge
from test_pr_gate_functional import HEAD, PARENT, run_gate
from workflow_steps import (
    KEYS,
    REVIEW_DECISIONS,
    ROOT,
    TEST_DECISIONS,
    WORKFLOWS,
    fires,
    gate_read,
    steps,
)

OLD_DECISIONS = ("run", "draft", "done", "bot-head")
VERDICT_SCRIPT = ROOT / "scripts" / "ci" / "require-test-verdict.sh"


def _t(v, sha=PARENT):
    return f"FUNCTIONAL-TEST: {v}\n<!-- tested-sha: {sha} -->"


def _r(v, sha=PARENT):
    return f"REVIEW: {v}\n<!-- reviewed-sha: {sha} -->"


def _posters(name, decision):
    key = KEYS[name]
    return [
        s
        for s in steps(name)
        if fires(s, key, decision) and ("gh pr comment" in s.get("run", "") or "uses" in s)
    ]


def _fired(name, decision):
    return [s for s in steps(name) if fires(s, KEYS[name], decision)]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_no_step_still_reads_an_old_decision_name(name):
    for s in steps(name):
        read = gate_read(s)
        if read:
            assert not read[1] & set(OLD_DECISIONS), s["if"]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_none_starts_no_gated_step(name):
    assert _fired(name, "none") == []


@pytest.mark.parametrize("name", WORKFLOWS)
def test_every_decision_except_none_starts_at_least_one_step(name):
    decisions = TEST_DECISIONS if name == "functional-test" else REVIEW_DECISIONS
    for d in decisions:
        if d != "none":
            assert _fired(name, d), d


@pytest.mark.parametrize(
    "actor", ["", "claude[bot]", "github-actions[bot]"], ids=["human", "claude", "gha"]
)
def test_draft_wins_over_bot_head_verdicts_and_carry(tmp_path, actor):
    made = make_main_merge(tmp_path)
    comments = [_t("PASS"), _r("APPROVE"), _t("FAIL", HEAD), _r("APPROVE", HEAD)]
    got = run_gate(tmp_path, ["src/a.py"], comments, draft=True, made=made, actor=actor)
    assert (got["test_action"], got["review_action"]) == ("none", "none")


def test_head_verdict_wins_over_bot_head(tmp_path):
    got = run_gate(
        tmp_path, ["src/a.py"], [_t("PASS", HEAD)], write=("src/a.py",), actor="claude[bot]"
    )
    assert got["test_action"] == "none"
    assert got["review_action"] == "agent"


def test_docs_only_bot_head_is_skipped_not_failed(tmp_path):
    got = run_gate(tmp_path, ["docs/x.md"], [], write=("docs/x.md",), actor="claude[bot]")
    assert got["test_action"] == "skip"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"files": ["src/a.py"], "write": ("src/a.py",)}, "agent"),
        ({"files": ["docs/x.md"], "write": ("docs/x.md",)}, "skip"),
        ({"files": ["src/a.py"], "write": ("src/a.py",), "actor": "claude[bot]"}, "fallback"),
        ({"files": ["src/a.py"], "comments": [_t("PASS", HEAD)]}, "none"),
        ({"files": ["src/a.py"], "draft": True}, "none"),
    ],
    ids=["agent", "skip", "fallback", "head-verdict", "draft"],
)
def test_real_gate_decision_leads_to_exactly_one_verdict_path(tmp_path, kwargs, expected):
    files = kwargs.pop("files")
    got = run_gate(tmp_path, files, **kwargs)
    assert got["test_action"] == expected
    posters = _posters("functional-test", expected)
    runs_agent = any("claude-code-action" in s.get("uses", "") for s in posters)
    comment_steps = [s for s in posters if "gh pr comment" in s.get("run", "")]
    fallback = [
        s
        for s in _fired("functional-test", expected)
        if "require-test-verdict.sh" in s.get("run", "")
    ]
    if expected == "none":
        assert not posters and not fallback
    elif expected == "agent":
        assert runs_agent and not comment_steps and fallback
    elif expected == "fallback":
        assert not runs_agent and not comment_steps and fallback
    else:
        assert not runs_agent and len(comment_steps) == 1 and not fallback


def test_fallback_decision_hands_the_verdict_script_the_value_it_matches():
    step = next(
        s
        for s in steps("functional-test")
        if "require-test-verdict.sh" in s.get("run", "") and fires(s, "test_action", "fallback")
    )
    outcome = step["env"]["OUTCOME"]
    m = re.fullmatch(
        r"\$\{\{ steps\.gate\.outputs\.test_action == 'fallback' && '([a-z-]+)' \|\| .+ \}\}",
        outcome,
    )
    assert m, outcome
    assert f'if [ "$outcome" = "{m[1]}" ]' in VERDICT_SCRIPT.read_text()


@pytest.mark.parametrize("name", WORKFLOWS)
def test_both_workflows_run_the_gate_from_the_default_branch(name):
    gate = next(s for s in steps(name) if s.get("id") == "gate")
    branch = "origin/${{ github.event.repository.default_branch }}"
    assert f"git show {branch}:scripts/ci/pr-gate.sh" in gate["run"]
    assert f"git show {branch}:scripts/ci/verdict.py" in gate["run"]
