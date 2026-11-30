import json

import pytest
import test_functional_postman
from test_ai_job_triggers import _gate, _job, evaluate
from test_functional_postman import pr as postman_pr
from test_pr_gate_functional import OWN, PARENT_TESTED, run_gate


def _steps_using(action):
    return [s for s in _job("functional-test")["steps"] if action in s.get("uses", "")]


@pytest.mark.parametrize("action", ["astral-sh/setup-uv", "actions/upload-artifact"])
def test_tester_setup_and_evidence_upload_are_skipped_on_a_bot_head(action):
    (step,) = _steps_using(action)
    assert not evaluate(step["if"], _gate(test_action="bot-head"))
    assert evaluate(step["if"], _gate(test_action="run"))


@pytest.mark.parametrize("actor", ["claude[bot]", "github-actions[bot]"])
def test_issue_59_scenario_bot_pushed_ansible_tests_commit_is_own_head_not_bot_head(
    tmp_path, actor
):
    got = run_gate(
        tmp_path,
        ["src/a.py", "infra/ansible/tests/x.py"],
        PARENT_TESTED,
        message=OWN,
        write=("infra/ansible/tests/x.py",),
        actor=actor,
    )
    assert (got["own_head"], got["bot_head"]) == ("true", "false")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"comments": ()},
        {"comments": PARENT_TESTED, "message": "test: other\n"},
        {"comments": PARENT_TESTED, "write": ("infra/ansible/tests/x.py", "src/b.py")},
        {"comments": PARENT_TESTED, "author": "Mascotte33"},
    ],
    ids=["parent-untested", "wrong-subject", "mixed-paths", "human-author"],
)
def test_bot_pushed_tests_commit_failing_any_own_head_condition_is_a_bot_head(tmp_path, kwargs):
    args = {"message": OWN, "write": ("infra/ansible/tests/x.py",), **kwargs}
    got = run_gate(tmp_path, ["src/a.py"], actor="claude[bot]", **args)
    assert (got["own_head"], got["bot_head"]) == ("false", "true")


@pytest.mark.parametrize(
    "write,own",
    [
        (("tests/.data/x.json",), "true"),
        (("infra/tests/sub/deep/x.py",), "true"),
        (("infra/tests",), "false"),
        ((".venv/lib/tests/x.py",), "false"),
        (("src/moonlight_control/testsuite/x.py",), "false"),
        (("TESTS/x.py",), "false"),
    ],
    ids=["hidden-in-tests", "nested", "file-named-tests", "venv-dot-dir", "testsuite", "uppercase"],
)
def test_tests_directory_match_edges(tmp_path, write, own):
    got = run_gate(tmp_path, ["src/a.py"], PARENT_TESTED, message=OWN, write=write)
    assert got["own_head"] == own


@pytest.fixture
def postman(tmp_path):
    return test_functional_postman.stack.__wrapped__(tmp_path)


INFRA_BODY = (
    "INFRA (the tester finished without a verdict for this head, postman reruns it once; "
    "agent step outcome: failure)"
)


def test_infra_fallback_neither_merges_nor_starts_a_fix_round(postman):
    run, started, _, data, *_ = postman
    run([postman_pr(head="i1", review="APPROVE", test=INFRA_BODY)])
    assert not (data / "merged.txt").exists()
    assert started() == []


def test_infra_fallback_with_a_review_is_rerun_once_then_reported_stalled(postman):
    run, started, inbox, data, _, state, _ = postman
    for _ in range(3):
        run([postman_pr(head="i2", review="APPROVE", test=INFRA_BODY)])
    reruns = (data / "rerun.txt").read_text().split() if (data / "rerun.txt").exists() else []
    assert len(reruns) == 1, "INFRA head with a review was never rerun: silent stall"
    assert inbox() == []
    db = json.loads((state / "postman.json").read_text())
    db["issues"]["13"]["infraAt"] -= 1801
    (state / "postman.json").write_text(json.dumps(db))
    run([postman_pr(head="i2", review="APPROVE", test=INFRA_BODY)])
    assert (data / "rerun.txt").read_text().split() == reruns
    assert any("STALLED" in m for m in inbox()), inbox()
    assert started() == []


def _age_infra(state, key="13"):
    db = json.loads((state / "postman.json").read_text())
    db["issues"][key]["infraAt"] -= 1801
    (state / "postman.json").write_text(json.dumps(db))


def test_infra_stalled_is_reported_once_per_head(postman):
    run, started, inbox, _, _, state, _ = postman
    run([postman_pr(head="i3", review="APPROVE", test=INFRA_BODY)])
    _age_infra(state)
    for _ in range(3):
        run([postman_pr(head="i3", review="APPROVE", test=INFRA_BODY)])
    assert sum("STALLED" in m for m in inbox()) == 1, inbox()
    assert started() == []


def test_infra_on_a_new_head_is_rerun_again(postman):
    run, _, inbox, data, _, _, _ = postman
    run([postman_pr(head="i4", review="APPROVE", test=INFRA_BODY)])
    run([postman_pr(head="i5", review="APPROVE", test=INFRA_BODY)])
    assert len((data / "rerun.txt").read_text().split()) == 2
    assert inbox() == []
