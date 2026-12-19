import os
import stat
import subprocess
from pathlib import Path

import pytest
import test_require_test_verdict as base
from git_commit_repo import make_main_merge
from test_pr_gate_functional import PARENT, run_gate
from workflow_steps import REVIEW_DECISIONS, TEST_DECISIONS, fires, steps, workflow

CI = Path(__file__).resolve().parent.parent / "scripts" / "ci"
STATUS = CI / "verdict-status.sh"
HEAD = base.HEAD


def _stub(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(base.GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    return bindir


def set_status(tmp_path, kind, head, value, **env):
    bindir = _stub(tmp_path)
    log = tmp_path / "statuses"
    log.touch()
    full = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")},
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "STUB_STATUSES": str(log),
        **env,
    }
    argv = ["bash", str(STATUS), kind, head, value]
    done = subprocess.run(argv, env=full, capture_output=True, text=True)  # noqa: S603 - fixed script path, stubbed gh
    return done, log.read_text().splitlines()


def posted(lines):
    assert len(lines) == 1, lines
    words = lines[0].rstrip("\t").split("\t")
    fields = dict(words[i + 1].split("=", 1) for i, w in enumerate(words) if w == "-f")
    return words[3], fields


def status_after(tmp_path, monkeypatch, comments, outcome, script=None, **kw):
    log = tmp_path / "statuses"
    log.touch()
    monkeypatch.setenv("STUB_STATUSES", str(log))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    if script:
        monkeypatch.setattr(base, "SCRIPT", script)
    base.run(tmp_path, comments, outcome, **kw)
    lines = log.read_text().splitlines()
    if not lines:
        return None
    path, fields = posted(lines)
    assert path == f"repos/o/r/statuses/{HEAD}"
    return fields["context"], fields["state"]


@pytest.mark.parametrize(
    "kind,value,context,state",
    [
        ("test", "PASS", "functional-test", "success"),
        ("test", "SKIPPED", "functional-test", "success"),
        ("test", "FAIL", "functional-test", "failure"),
        ("test", "INFRA", "functional-test", "failure"),
        ("test", "", "functional-test", "pending"),
        ("review", "APPROVE", "review", "success"),
        ("review", "CHANGES-REQUESTED", "review", "failure"),
        ("review", "INFRA", "review", "failure"),
        ("review", "", "review", "pending"),
        ("test", "APPROVE", "functional-test", "failure"),
        ("review", "PASS", "review", "failure"),
    ],
)
def test_each_verdict_maps_to_one_status_on_the_head(tmp_path, kind, value, context, state):
    done, lines = set_status(tmp_path, kind, HEAD, value)
    assert done.returncode == 0, done.stderr
    path, fields = posted(lines)
    assert path == f"repos/o/r/statuses/{HEAD}"
    assert (fields["context"], fields["state"]) == (context, state)
    assert fields["description"] == f"{context}: {value or 'no verdict yet'}"
    assert "target_url" not in fields


def test_status_links_the_run_that_set_it(tmp_path):
    done, lines = set_status(tmp_path, "test", HEAD, "PASS", GITHUB_RUN_ID="42")
    assert posted(lines)[1]["target_url"] == "https://github.com/o/r/actions/runs/42"


@pytest.mark.parametrize(
    "kind,head", [("tests", HEAD), ("test", "main"), ("review", "A" * 40), ("test", "a" * 39)]
)
def test_bad_kind_or_head_exits_2_and_sets_nothing(tmp_path, kind, head):
    done, lines = set_status(tmp_path, kind, head, "PASS")
    assert done.returncode == 2
    assert lines == []


@pytest.mark.parametrize(
    "comments,outcome,state",
    [
        (
            [f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->"],
            "check",
            "success",
        ),
        ([f"FUNCTIONAL-TEST: SKIPPED\n<!-- tested-sha: {HEAD} -->"], "success", "success"),
        ([f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {HEAD} -->"], "success", "failure"),
        ([], "check", "pending"),
        ([f"FUNCTIONAL-TEST: INFRA (timed out)\n<!-- tested-sha: {HEAD} -->"], "check", "pending"),
        ([], "failure", "failure"),
        ([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {'1' * 40} -->"], "success", "failure"),
        (
            [("Mascotte33", f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->")],
            "success",
            "failure",
        ),
        ([], "bot-head", "failure"),
    ],
    ids=[
        "pass",
        "skipped",
        "fail",
        "missing",
        "tester-infra",
        "infra",
        "old-head",
        "untrusted",
        "bot",
    ],
)
def test_tester_gate_sets_the_functional_test_status(
    tmp_path, monkeypatch, comments, outcome, state
):
    assert status_after(tmp_path, monkeypatch, comments, outcome) == ("functional-test", state)


def test_testers_own_commit_infra_sets_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("OWN_COMMIT", "true")
    got = status_after(tmp_path, monkeypatch, [], "bot-head")
    assert got == ("functional-test", "failure")


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_closed_pr_gets_no_status(tmp_path, monkeypatch, state):
    assert status_after(tmp_path, monkeypatch, [], "failure", state=state) is None


@pytest.mark.parametrize(
    "comments,outcome,state",
    [
        ([f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->"], "check", "success"),
        ([f"REVIEW: CHANGES-REQUESTED\n<!-- reviewed-sha: {HEAD} -->"], "check", "failure"),
        ([], "check", "pending"),
        ([f"REVIEW: APPROVE\n<!-- reviewed-sha: {'1' * 40} -->"], "failure", "failure"),
        ([f"REVIEW: INFRA\n<!-- reviewed-sha: {HEAD} -->"], "success", "failure"),
    ],
    ids=["approve", "changes", "missing", "infra-old-head", "infra-again"],
)
def test_review_gate_sets_the_review_status(tmp_path, monkeypatch, comments, outcome, state):
    script = CI / "require-review-verdict.sh"
    got = status_after(tmp_path, monkeypatch, comments, outcome, script=script)
    assert got == ("review", state)


def _status_step(name):
    return next(
        s
        for s in steps(name)
        if "verdict-status.sh" in s.get("run", "") and "require-" not in s.get("run", "")
    )


def test_status_steps_fire_only_where_no_require_script_runs():
    test_step = _status_step("functional-test")
    review_step = _status_step("review")
    assert [d for d in TEST_DECISIONS if fires(test_step, "test_action", d)] == ["carry", "skip"]
    assert [d for d in REVIEW_DECISIONS if fires(review_step, "review_action", d)] == ["carry"]
    assert test_step["env"] == {
        "VALUE": "${{ steps.gate.outputs.test_action == 'skip' && 'SKIPPED'"
        " || steps.gate.outputs.carry_test }}",
        "HEAD_SHA": "${{ steps.gate.outputs.head }}",
    }
    assert review_step["env"] == {
        "VALUE": "${{ steps.gate.outputs.carry_review }}",
        "HEAD_SHA": "${{ steps.gate.outputs.head }}",
    }
    assert 'verdict-status.sh" test "$HEAD_SHA" "$VALUE"' in test_step["run"]
    assert 'verdict-status.sh" review "$HEAD_SHA" "$VALUE"' in review_step["run"]


@pytest.mark.parametrize("name", ["functional-test", "review"])
def test_status_step_comes_after_the_verdict_comment(name):
    names = steps(name)
    idx = names.index(_status_step(name))
    action = "test_action" if name == "functional-test" else "review_action"
    for decision in ("carry", "skip") if name == "functional-test" else ("carry",):
        comment = next(
            i
            for i, s in enumerate(names)
            if "gh pr comment" in s.get("run", "") and fires(s, action, decision)
        )
        assert comment < idx


@pytest.mark.parametrize("name", ["functional-test", "review"])
def test_workflows_may_write_statuses_and_copy_the_script_from_the_default_branch(name):
    assert workflow(name)["permissions"]["statuses"] == "write"
    for s in steps(name):
        run = s.get("run", "")
        if "git show" in run and "require-" in run:
            assert ':scripts/ci/verdict-status.sh > "$RUNNER_TEMP/verdict-status.sh"' in run


@pytest.mark.parametrize(
    "comments,value,state",
    [
        ([f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {PARENT} -->"], "PASS", "success"),
        ([f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {PARENT} -->"], "FAIL", "failure"),
    ],
    ids=["pass", "fail"],
)
def test_carried_verdict_sets_the_same_status_on_the_new_head(tmp_path, comments, value, state):
    gate_dir = tmp_path / "gate"
    gate_dir.mkdir()
    got = run_gate(gate_dir, ["src/a.py"], comments, made=make_main_merge(gate_dir))
    assert (got["test_action"], got["carry_test"]) == ("carry", value)
    assert got["head"] != PARENT
    assert fires(_status_step("functional-test"), "test_action", got["test_action"])
    done, lines = set_status(tmp_path, "test", got["head"], got["carry_test"])
    assert done.returncode == 0, done.stderr
    path, fields = posted(lines)
    assert path == f"repos/o/r/statuses/{got['head']}"
    assert (fields["context"], fields["state"]) == ("functional-test", state)


@pytest.mark.parametrize(
    "script,outcome,prefix",
    [
        (CI / "require-test-verdict.sh", "failure", "FUNCTIONAL-TEST: INFRA"),
        (CI / "require-test-verdict.sh", "bot-head", "FUNCTIONAL-TEST: FAIL"),
        (CI / "require-review-verdict.sh", "failure", "REVIEW: INFRA"),
    ],
)
def test_failed_status_post_still_leaves_the_fallback_comment_and_fails_loudly(
    tmp_path, monkeypatch, script, outcome, prefix
):
    broken = base.GH_STUB.replace('"api -X") {', '"api -X") exit 1; {')
    assert broken != base.GH_STUB
    monkeypatch.setattr(base, "GH_STUB", broken)
    monkeypatch.setattr(base, "SCRIPT", script)
    with pytest.raises(subprocess.CalledProcessError):
        base.run(tmp_path, [], outcome)
    args = [a for a in (tmp_path / "posted").read_text().split("\0") if a]
    assert args[args.index("--body") + 1].startswith(prefix)


@pytest.mark.parametrize("script", ["require-test-verdict.sh", "require-review-verdict.sh"])
def test_failed_status_post_in_check_mode_still_reports_missing(tmp_path, monkeypatch, script):
    broken = base.GH_STUB.replace('"api -X") {', '"api -X") exit 1; {')
    monkeypatch.setattr(base, "GH_STUB", broken)
    monkeypatch.setattr(base, "SCRIPT", CI / script)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    with pytest.raises(subprocess.CalledProcessError):
        base.run(tmp_path, [], "check")
    assert (tmp_path / "out").read_text() == "missing=true\n"
