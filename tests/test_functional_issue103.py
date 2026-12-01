import test_pr_gate_functional as gate
from test_functional_postman import pr, stack  # noqa: F401 - stack is a pytest fixture
from test_pr_gate_functional import HEAD, run_gate

NO_CI = (
    "postman | PR #15 | STALLED | no CI run 30 min after the head | https://example.test/pull/15"
)


def test_gate_with_unreadable_jobs_reports_no_ci_and_exits_zero(tmp_path, monkeypatch):
    real_dumps = gate.json.dumps

    def corrupt(obj, *a, **k):
        if isinstance(obj, dict) and "jobs" in obj:
            return "{not json"
        return real_dumps(obj, *a, **k)

    monkeypatch.setattr(gate.json, "dumps", corrupt)
    got = run_gate(tmp_path, ["src/a.py"], jobs=("success",))
    assert got["ci_green"] == "false"
    assert (got["test_action"], got["review_action"]) == ("no-ci", "no-ci")


def test_draft_wins_over_no_ci(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], draft=True, jobs=("skipped",))
    assert got["ci_green"] == "false"
    assert (got["test_action"], got["review_action"]) == ("draft", "draft")


def test_green_run_for_an_older_head_never_starts_tester_or_reviewer(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], run_sha="b" * 40, jobs=("success",))
    assert (got["test_action"], got["review_action"]) == ("no-ci", "no-ci")


def test_green_run_for_the_head_lets_tester_and_reviewer_run(tmp_path):
    got = run_gate(tmp_path, ["src/a.py"], run_sha=HEAD, jobs=("success", "skipped"))
    assert (got["test_action"], got["review_action"]) == ("run", "run")


def test_only_another_workflow_green_stalls_as_no_ci_and_never_merges(stack):  # noqa: F811
    run, _, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"] = [
        {"name": "record", "workflowName": "Progress GIF", "conclusion": "SUCCESS"}
    ]
    run([p])
    assert not (data / "merged.txt").exists()
    assert inbox() == [NO_CI]


def test_one_failed_ci_job_beside_a_green_one_never_merges(stack):  # noqa: F811
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"].append(
        {"name": "ansible", "workflowName": "CI", "conclusion": "FAILURE"}
    )
    run([p])
    assert not (data / "merged.txt").exists()


def test_ci_still_running_is_not_merged_and_not_reported_as_no_ci(stack):  # noqa: F811
    run, _, inbox, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"].append({"name": "ansible", "workflowName": "CI", "conclusion": ""})
    run([p])
    assert not (data / "merged.txt").exists()
    assert NO_CI not in inbox()


def test_check_without_a_workflow_name_is_not_ci(stack):  # noqa: F811
    run, _, _, data, *_ = stack
    p = pr(review="APPROVE", test="PASS")
    p["statusCheckRollup"] = [{"name": "python", "workflowName": "", "conclusion": "SUCCESS"}]
    run([p])
    assert not (data / "merged.txt").exists()
