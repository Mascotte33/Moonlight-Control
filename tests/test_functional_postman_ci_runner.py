import json
import time

import pytest
from postman_helpers import (
    PWSH,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


LOCAL_RUNNER = '["self-hosted","linux","control"]'


def failed_run(run_id=41):
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return json.dumps([{"databaseId": run_id, "createdAt": created}])


def unstarted_jobs():
    return json.dumps({"jobs": [{"databaseId": 9, "conclusion": "failure", "steps": []}]})


def test_billing_block_moves_ci_to_the_local_runner_and_reruns_once(stack):
    run, _, inbox, data, *_ = stack
    billing = "The job was not started because recent account payments have failed."
    files = {
        "failed-runs_json": failed_run(),
        "run-view_json": unstarted_jobs(),
        "annotations_txt": billing,
    }
    run([], **files)
    run([], **files)
    assert (data / "var.txt").read_text().strip() == LOCAL_RUNNER
    assert (data / "rerun.txt").read_text().split() == ["41"]
    assert [m.split(" | ")[2] for m in inbox()] == ["INFRA"]


def test_billing_block_without_a_switched_variable_reruns_nothing(stack):
    run, _, inbox, data, *_ = stack
    (data / "var-locked").write_text("")
    billing = "The job was not started because recent account payments have failed."
    files = {
        "failed-runs_json": failed_run(),
        "run-view_json": unstarted_jobs(),
        "annotations_txt": billing,
    }
    run([], **files)
    assert not (data / "rerun.txt").exists()
    assert [m.split(" | ")[2] for m in inbox()] == ["FAILED"]


def test_ordinary_failure_keeps_github_runners(stack):
    run, _, inbox, data, *_ = stack
    files = {"failed-runs_json": failed_run(), "run-view_json": unstarted_jobs()}
    run([], annotations_txt="Process exited with code 1", **files)
    assert not (data / "var.txt").exists()
    assert not (data / "rerun.txt").exists()
    assert inbox() == []


def test_local_runner_probes_github_once_per_day(stack):
    run, _, inbox, data, _, state, _ = stack
    (data / "var.txt").write_text(LOCAL_RUNNER)
    (state / "postman.json").write_text(json.dumps({"ciRunnerProbe": "2000-01-01"}))
    run([])
    assert not (data / "var.txt").exists()
    (data / "var.txt").write_text(LOCAL_RUNNER)
    run([])
    assert (data / "var.txt").read_text().strip() == LOCAL_RUNNER
    assert [m.split(" | ")[2] for m in inbox()] == ["INFO"]
