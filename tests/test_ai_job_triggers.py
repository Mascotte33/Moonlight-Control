import re

import pytest
from git_commit_repo import make_main_merge
from test_pr_gate_functional import HEAD, PARENT, SCRIPT, run_gate
from workflow_steps import (
    KEYS,
    REVIEW_DECISIONS,
    TEST_DECISIONS,
    WORKFLOWS,
    agent_step,
    fires,
    gate_read,
    job,
    step,
    steps,
    workflow,
)

JOB_IF = (
    "github.event.workflow_run.event == 'pull_request'"
    " && github.event.workflow_run.conclusion == 'success'"
    " && github.event.workflow_run.pull_requests[0]"
)
CHECK_IF = "!cancelled() && steps.agent.outcome != 'skipped' && steps.agent.outcome"
MISSING_IF = "!cancelled() && steps.check.outputs.missing == 'true'"
RETRY_IF = f"{MISSING_IF} && steps.usage.outputs.allowed == 'true'"
DECISIONS = {"test_action": TEST_DECISIONS, "review_action": REVIEW_DECISIONS}


def _decide(tmp_path, files=("src/a.py",), comments=(), **kwargs):
    return run_gate(tmp_path, list(files), comments, **kwargs)


def _verdict_step():
    return [s for s in steps("functional-test") if "require-test-verdict.sh" in s.get("run", "")][
        -1
    ]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_job_runs_only_on_green_ci_of_a_pull_request_for_any_actor(name):
    cond = job(name)["if"]
    assert cond == JOB_IF
    assert "actor" not in cond
    assert "[bot]" not in cond


@pytest.mark.parametrize("name", WORKFLOWS)
def test_only_ci_completion_triggers_so_comments_cannot_loop(name):
    wf = workflow(name)
    on = wf.get("on") or wf[True]
    assert on == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}


@pytest.mark.parametrize("name", WORKFLOWS)
def test_every_gated_step_reads_only_one_decision_of_its_own_workflow(name):
    for s in steps(name):
        read = gate_read(s)
        if read is not None:
            key, decisions, _ = read
            assert key == KEYS[name]
            assert decisions <= set(DECISIONS[key])
            assert "none" not in decisions


@pytest.mark.parametrize("key", DECISIONS)
def test_gate_can_emit_only_the_decisions_the_workflows_know(key):
    emitted = set(re.findall(rf"\b{key}=([a-z]+)", SCRIPT.read_text()))
    assert emitted == set(DECISIONS[key])


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_never_runs_on_drafts(tmp_path, name):
    got = _decide(
        tmp_path, comments=["REVIEW: APPROVE"], draft=True, made=make_main_merge(tmp_path)
    )
    assert not fires(agent_step(name), KEYS[name], got[KEYS[name]])
    assert [s for s in steps(name) if fires(s, KEYS[name], got[KEYS[name]])] == []


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_runs_for_a_new_code_head(tmp_path, name):
    got = _decide(tmp_path, write=("src/a.py",))
    assert fires(agent_step(name), KEYS[name], got[KEYS[name]])


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_runs_only_when_the_gate_says_agent(name):
    key = KEYS[name]
    for decision in DECISIONS[key]:
        assert fires(agent_step(name), key, decision) is (decision == "agent")
    assert gate_read(agent_step(name))[2] is None


@pytest.mark.parametrize("name", WORKFLOWS)
@pytest.mark.parametrize(
    "run_sha,jobs",
    [(HEAD, ("skipped", "skipped")), ("b" * 40, ("success",)), ("", ())],
    ids=["draft-run-all-skipped", "older-head", "no-run"],
)
def test_nothing_posts_a_verdict_without_green_ci_for_the_current_head(
    tmp_path, name, run_sha, jobs
):
    (tmp_path / "m").mkdir()
    (tmp_path / "d").mkdir()
    carried = _decide(
        tmp_path / "m",
        comments=["REVIEW: APPROVE", "FUNCTIONAL-TEST: PASS"],
        made=make_main_merge(tmp_path),
        run_sha=run_sha,
        jobs=jobs,
    )
    docs = _decide(tmp_path / "d", files=("docs/plan.md",), run_sha=run_sha, jobs=jobs)
    for got in (carried, docs):
        assert [s for s in steps(name) if fires(s, KEYS[name], got[KEYS[name]])] == []


@pytest.mark.parametrize("name", WORKFLOWS)
def test_gate_gets_the_triggering_run_and_its_head(name):
    gate = step(name, "gate")
    assert gate["env"]["RUN_ID"] == "${{ github.event.workflow_run.id }}"
    assert gate["env"]["RUN_SHA"] == "${{ github.event.workflow_run.head_sha }}"


def test_reviewer_runs_once_per_head_sha(tmp_path):
    got = _decide(tmp_path, comments=[f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->"])
    assert not fires(agent_step("review"), "review_action", got["review_action"])


def test_tester_runs_once_per_head_sha_and_not_on_its_own_commit(tmp_path):
    done = _decide(tmp_path, comments=[f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"])
    assert not fires(agent_step("functional-test"), "test_action", done["test_action"])
    own = tmp_path / "own"
    own.mkdir()
    got = _decide(
        own,
        comments=[f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->"],
        message="test: functional coverage for #96\n",
    )
    assert got["test_action"] == "carry"
    assert not fires(agent_step("functional-test"), "test_action", "carry")


@pytest.mark.parametrize("decision", TEST_DECISIONS)
def test_tester_verdict_fallback_runs_whenever_the_agent_could_have_run(decision):
    assert fires(_verdict_step(), "test_action", decision) is (decision in ("agent", "fallback"))


def test_tester_verdict_fallback_is_skipped_when_a_newer_push_cancels_the_run():
    assert gate_read(_verdict_step())[2] == "!cancelled()"


def test_tester_verdict_fallback_never_derives_a_carry_over():
    s = _verdict_step()
    assert "PARENT_SHA" not in s["env"]
    assert "own-head" not in s["env"]["OUTCOME"]
    assert "outputs.parent" not in str(s)


def test_tester_verdict_fallback_runs_after_agent_failure_and_uses_main_script():
    s = _verdict_step()
    assert s["if"].startswith("!cancelled()")
    assert "git show origin/" in s["run"]
    assert "steps.agent.outcome" in s["env"]["OUTCOME"]


def test_docs_only_skip_verdict_is_posted_once_per_head(tmp_path):
    s = next(s for s in steps("functional-test") if "SKIPPED" in s.get("run", ""))
    got = _decide(tmp_path, files=("docs/plan.md",))
    assert fires(s, "test_action", got["test_action"])
    done = tmp_path / "done"
    done.mkdir()
    again = _decide(
        done,
        files=("docs/plan.md",),
        comments=[f"FUNCTIONAL-TEST: SKIPPED\n<!-- tested-sha: {HEAD} -->"],
    )
    assert not fires(s, "test_action", again["test_action"])
    assert "tested-sha: ${{ steps.gate.outputs.head }}" in s["run"]


def test_tester_is_told_to_mark_its_verdict_with_the_head_sha():
    assert (
        "tested-sha: ${{ steps.gate.outputs.head }}"
        in agent_step("functional-test")["with"]["prompt"]
    )


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_failure_does_not_stop_the_verdict_check(name):
    assert agent_step(name)["continue-on-error"] is True


@pytest.mark.parametrize("name", WORKFLOWS)
def test_missing_verdict_gets_one_retry_then_a_fallback(name):
    check, retry = step(name, "check"), step(name, "retry")
    assert "check" in check["run"] and "git show origin/" in check["run"]
    assert check["if"] == CHECK_IF
    assert retry["if"] == RETRY_IF
    assert "steps.gate.outputs.head" in retry["with"]["prompt"]
    all_steps = steps(name)
    assert all_steps.index(check) < all_steps.index(retry) < len(all_steps) - 1


@pytest.mark.parametrize("name,kind", [("review", "review"), ("functional-test", "test")])
def test_merge_of_main_carries_the_verdict_instead_of_running_the_agent(tmp_path, name, kind):
    comments = [
        f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->",
        f"REVIEW: APPROVE\n<!-- reviewed-sha: {PARENT} -->",
    ]
    got = _decide(tmp_path, comments=comments, made=make_main_merge(tmp_path))
    key = KEYS[name]
    assert got[key] == "carry"
    assert not fires(agent_step(name), key, got[key])
    carry = next(s for s in steps(name) if f"carry_{kind}" in s.get("run", ""))
    assert fires(carry, key, got[key])
    assert not fires(carry, key, "agent")
    assert "-sha: ${{ steps.gate.outputs.head }}" in carry["run"]
    assert "${{ steps.gate.outputs.carry_why }}" in carry["run"]


def test_tester_does_not_run_on_a_bot_pushed_head_and_the_fallback_names_it(tmp_path):
    got = _decide(tmp_path, write=("src/a.py",), actor="claude[bot]")
    assert got["test_action"] == "fallback"
    assert not fires(agent_step("functional-test"), "test_action", got["test_action"])
    assert fires(_verdict_step(), "test_action", got["test_action"])
    outcome = _verdict_step()["env"]["OUTCOME"]
    assert outcome.startswith("${{ steps.gate.outputs.test_action == 'fallback' && 'bot-head'")


def test_tester_gate_gets_the_actor_that_claude_code_action_checks():
    assert step("functional-test", "gate")["env"]["ACTOR"] == "${{ github.actor }}"


def test_tester_never_allows_bots_so_its_own_push_cannot_start_it_again():
    assert "allowed_bots" not in agent_step("functional-test")["with"]


def test_reviewer_allows_the_tester_bots_and_cannot_push():
    assert agent_step("review")["with"]["allowed_bots"] == "claude,github-actions"
    assert workflow("review")["permissions"]["contents"] == "read"
