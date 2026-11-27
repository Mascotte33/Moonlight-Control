import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    "review": ROOT / ".github" / "workflows" / "review.yml",
    "functional-test": ROOT / ".github" / "workflows" / "functional-test.yml",
}
TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>==|!=|&&|\|\||!|\(|\)|,)"
    r"|(?P<path>[A-Za-z_][\w\-]*(?:\[\d+\]|\.[\w\-]+)*))"
)


def _tokens(expr):
    pos, out = 0, []
    expr = expr.strip()
    if expr.startswith("${{"):
        expr = expr[3:-2]
    while pos < len(expr.rstrip()):
        m = TOKEN.match(expr, pos)
        assert m, f"cannot parse {expr[pos:]!r}"
        out.append(m)
        pos = m.end()
    return out


def _lookup(ctx, path):
    node = ctx
    for part in re.findall(r"[\w\-]+|\[\d+\]", path):
        if part.startswith("["):
            idx = int(part[1:-1])
            node = node[idx] if isinstance(node, list) and idx < len(node) else None
        else:
            node = node.get(part) if isinstance(node, dict) else None
    return node


def evaluate(expr, ctx):
    toks = _tokens(expr)
    i = 0

    def peek():
        return toks[i] if i < len(toks) else None

    def take():
        nonlocal i
        i += 1
        return toks[i - 1]

    def primary():
        t = take()
        if t["str"]:
            return t["str"][1:-1].replace("''", "'")
        if t["op"] == "!":
            return not primary()
        if t["op"] == "(":
            v = disj()
            take()
            return v
        name = t["path"]
        if peek() is not None and peek()["op"] == "(":
            take()
            args = []
            if peek()["op"] == ")":
                take()
            else:
                args.append(disj())
                while take()["op"] == ",":
                    args.append(disj())
            return {
                "endsWith": lambda a, b: str(a or "").lower().endswith(b.lower()),
                "startsWith": lambda a, b: str(a or "").lower().startswith(b.lower()),
                "contains": lambda a, b: b.lower() in str(a or "").lower(),
                "always": lambda *_: True,
                "cancelled": lambda *_: bool(ctx.get("cancelled")),
            }[name](*args)
        if name in ("true", "false"):
            return name == "true"
        return _lookup(ctx, name)

    def cmp():
        left = primary()
        while peek() is not None and peek()["op"] in ("==", "!="):
            op = take()["op"]
            right = primary()
            left = (left == right) if op == "==" else (left != right)
        return left

    def conj():
        left = cmp()
        while peek() is not None and peek()["op"] == "&&":
            take()
            right = cmp()
            left = left and right
        return left

    def disj():
        left = conj()
        while peek() is not None and peek()["op"] == "||":
            take()
            right = conj()
            left = left or right
        return left

    return bool(disj())


def _workflow(name):
    return yaml.safe_load(WORKFLOWS[name].read_text())


def _job(name):
    return next(iter(_workflow(name)["jobs"].values()))


def _run(actor="mlc-builder[bot]", triggering="mlc-builder[bot]", attempt=1, **overrides):
    run = {
        "event": "pull_request",
        "conclusion": "success",
        "pull_requests": [{"number": 49}],
        "actor": {"login": actor},
        "triggering_actor": {"login": triggering},
        "run_attempt": attempt,
        "head_sha": "a" * 40,
    }
    run.update(overrides)
    return {"github": {"event": {"workflow_run": run}}}


@pytest.mark.parametrize("name", WORKFLOWS)
@pytest.mark.parametrize(
    "ctx",
    [
        _run(),
        _run(actor="github-actions[bot]", triggering="github-actions[bot]"),
        _run(actor="claude[bot]", triggering="claude[bot]"),
        _run(actor="Mascotte33", triggering="Mascotte33"),
        _run(actor="mlc-builder[bot]", triggering="Mascotte33", attempt=2),
        _run(actor="Mascotte33", triggering="mlc-builder[bot]", attempt=3),
    ],
    ids=["builder-bot", "actions-bot", "claude-bot", "human", "human-rerun", "bot-rerun"],
)
def test_job_runs_for_every_pr_head_regardless_of_actor(name, ctx):
    assert evaluate(_job(name)["if"], ctx)


@pytest.mark.parametrize("name", WORKFLOWS)
@pytest.mark.parametrize(
    "ctx",
    [
        _run(conclusion="failure"),
        _run(conclusion="cancelled"),
        _run(event="push", pull_requests=[]),
        _run(pull_requests=[]),
    ],
    ids=["ci-red", "ci-cancelled", "main-push", "no-pr"],
)
def test_job_still_requires_green_ci_on_a_pull_request(name, ctx):
    assert not evaluate(_job(name)["if"], ctx)


@pytest.mark.parametrize("name", WORKFLOWS)
def test_job_condition_has_no_actor_filter(name):
    cond = _job(name)["if"]
    assert "actor" not in cond
    assert "[bot]" not in cond


@pytest.mark.parametrize("name", WORKFLOWS)
def test_only_ci_completion_triggers_so_comments_cannot_loop(name):
    wf = _workflow(name)
    on = wf.get("on") or wf[True]
    assert on == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}


def _gate(**outputs):
    base = {"draft": "false", "testable": "true", "tested": "", "reviewed": "", "own_head": ""}
    base.update(outputs)
    return {"steps": {"gate": {"outputs": base}, "agent": {"outcome": "success"}}}


def _agent_step(name):
    return next(s for s in _job(name)["steps"] if "claude-code-action" in s.get("uses", ""))


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_never_runs_on_drafts(name):
    assert not evaluate(_agent_step(name)["if"], _gate(draft="true"))


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_runs_when_gate_from_main_lacks_new_outputs(name):
    assert evaluate(_agent_step(name)["if"], _gate())


def test_reviewer_runs_once_per_head_sha():
    cond = _agent_step("review")["if"]
    assert evaluate(cond, _gate(reviewed="false"))
    assert not evaluate(cond, _gate(reviewed="true"))


def test_tester_runs_once_per_head_sha_and_not_on_its_own_commit():
    cond = _agent_step("functional-test")["if"]
    assert evaluate(cond, _gate(tested="false", own_head="false"))
    assert not evaluate(cond, _gate(tested="true"))
    assert not evaluate(cond, _gate(own_head="true"))


def _verdict_step():
    return [
        s for s in _job("functional-test")["steps"] if "require-test-verdict.sh" in s.get("run", "")
    ][-1]


@pytest.mark.parametrize(
    "outputs,runs",
    [
        ({}, True),
        ({"own_head": "true"}, True),
        ({"tested": "true"}, False),
        ({"draft": "true"}, False),
        ({"testable": "false"}, False),
    ],
)
def test_tester_verdict_fallback_runs_whenever_the_agent_could_have_run(outputs, runs):
    assert evaluate(_verdict_step()["if"], _gate(**outputs)) is runs


def test_tester_verdict_fallback_is_skipped_when_a_newer_push_cancels_the_run():
    cond = _verdict_step()["if"]
    assert evaluate(cond, {**_gate(), "cancelled": False})
    assert not evaluate(cond, {**_gate(), "cancelled": True})


def test_tester_verdict_fallback_passes_the_parent_for_carry_over():
    step = _verdict_step()
    assert step["env"]["PARENT_SHA"] == "${{ steps.gate.outputs.parent }}"
    assert '"$PARENT_SHA"' in step["run"]


def test_tester_verdict_fallback_runs_after_agent_failure_and_uses_main_script():
    step = _verdict_step()
    assert step["if"].startswith("!cancelled()")
    assert "git show origin/" in step["run"]
    assert "steps.agent.outcome" in step["env"]["OUTCOME"]


def test_docs_only_skip_verdict_is_posted_once_per_head():
    step = next(s for s in _job("functional-test")["steps"] if "SKIPPED" in s.get("run", ""))
    assert evaluate(step["if"], _gate(testable="false"))
    assert not evaluate(step["if"], _gate(testable="false", tested="true"))
    assert "tested-sha: ${{ steps.gate.outputs.head }}" in step["run"]


def test_tester_is_told_to_mark_its_verdict_with_the_head_sha():
    assert (
        "tested-sha: ${{ steps.gate.outputs.head }}"
        in _agent_step("functional-test")["with"]["prompt"]
    )


def test_evaluator_matches_the_old_actor_filter_so_this_suite_would_catch_it():
    old = (
        "github.event.workflow_run.pull_requests[0]"
        " && !endsWith(github.event.workflow_run.actor.login, '[bot]')"
    )
    assert not evaluate(old, _run())
    assert evaluate(old, _run(actor="Mascotte33"))


def _after(agent, missing=None):
    ctx = _gate()
    ctx["steps"]["agent"]["outcome"] = agent
    ctx["steps"]["check"] = {"outputs": {"missing": missing}}
    return ctx


def _step(name, key):
    return next(s for s in _job(name)["steps"] if s.get("id") == key)


@pytest.mark.parametrize("name", WORKFLOWS)
def test_agent_failure_does_not_stop_the_verdict_check(name):
    assert _agent_step(name)["continue-on-error"] is True


@pytest.mark.parametrize("name", WORKFLOWS)
def test_missing_verdict_gets_one_retry_then_a_fallback(name):
    check, retry = _step(name, "check"), _step(name, "retry")
    assert "check" in check["run"] and "git show origin/" in check["run"]
    assert evaluate(check["if"], _after("failure"))
    assert not evaluate(check["if"], _after("skipped"))
    assert evaluate(retry["if"], _after("success", "true"))
    assert not evaluate(retry["if"], _after("success", "false"))
    assert "steps.gate.outputs.head" in retry["with"]["prompt"]
    steps = _job(name)["steps"]
    assert steps.index(check) < steps.index(retry) < len(steps) - 1


@pytest.mark.parametrize("name,kind", [("review", "review"), ("functional-test", "test")])
def test_merge_of_main_carries_the_verdict_instead_of_running_the_agent(name, kind):
    carried = _gate(**{f"carry_{kind}": "APPROVE" if kind == "review" else "PASS"})
    assert not evaluate(_agent_step(name)["if"], carried)
    carry = next(s for s in _job(name)["steps"] if f"carry_{kind}" in s.get("run", ""))
    assert evaluate(carry["if"], carried)
    assert not evaluate(carry["if"], _gate())
    assert "-sha: ${{ steps.gate.outputs.head }}" in carry["run"]


def test_tester_does_not_run_on_a_bot_pushed_head_and_the_fallback_names_it():
    cond = _agent_step("functional-test")["if"]
    assert not evaluate(cond, _gate(bot_head="true"))
    assert evaluate(_verdict_step()["if"], _gate(bot_head="true"))
    outcome = _verdict_step()["env"]["OUTCOME"]
    assert "'bot-head'" in outcome
    assert outcome.index("'own-head'") < outcome.index("'bot-head'")


def test_tester_gate_gets_the_actor_that_claude_code_action_checks():
    gate = next(s for s in _job("functional-test")["steps"] if s.get("id") == "gate")
    assert gate["env"]["ACTOR"] == "${{ github.actor }}"


def test_tester_never_allows_bots_so_its_own_push_cannot_start_it_again():
    assert "allowed_bots" not in _agent_step("functional-test")["with"]


def test_reviewer_allows_the_tester_bots_and_cannot_push():
    assert _agent_step("review")["with"]["allowed_bots"] == "claude,github-actions"
    assert _workflow("review")["permissions"]["contents"] == "read"
