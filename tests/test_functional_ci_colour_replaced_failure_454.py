import json
import os
import subprocess

import pytest
from postman_helpers import AGENTS, PWSH, pr
from test_merge_pr import HEAD, assert_refused, gate

__all__ = ["gate"]

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

OLD_AT = "2026-12-28T22:00:00Z"
NEW_AT = "2026-12-28T22:10:00Z"


def job(name, conclusion, started, workflow="CI"):
    return {"name": name, "workflowName": workflow, "conclusion": conclusion, "startedAt": started}


def reopened(new_python, new_shard="SUCCESS", tail=()):
    return [
        job("python", "SKIPPED", OLD_AT),
        job("python-tests (1)", "CANCELLED", OLD_AT),
        job("python", "FAILURE", OLD_AT),
        job("python-tests (1)", new_shard, NEW_AT),
        job("python", new_python, NEW_AT),
        *tail,
    ]


def pull(checks):
    return {**pr(head=HEAD, review="APPROVE", test="PASS"), "statusCheckRollup": checks}


def test_merge_gate_merges_after_the_new_run_replaced_the_failed_gate(gate):
    merge, data = gate
    result = merge(pull(reopened("SUCCESS")))
    assert result.returncode == 0, result.stderr
    assert (data / "merged.txt").read_text().split() == ["15"]


@pytest.mark.parametrize(
    ("checks", "colour"),
    [
        (reopened("FAILURE"), "red"),
        (reopened("SUCCESS", new_shard="FAILURE"), "red"),
        (reopened("SUCCESS", tail=[job("ansible", "FAILURE", OLD_AT)]), "red"),
        (reopened(""), "running"),
    ],
    ids=["newest-gate-failed", "newest-shard-failed", "last-job-not-replaced", "gate-running"],
)
def test_merge_gate_still_refuses(gate, checks, colour):
    merge, data = gate
    assert_refused(merge(pull(checks)), data, f"CI on {HEAD} is {colour}, not green")


@pytest.mark.parametrize(
    ("new_python", "merged", "started"),
    [("SUCCESS", True, False), ("FAILURE", False, True)],
    ids=["replaced-no-fix-round", "newest-failure-starts-fix-round"],
)
def test_postman_pass_on_a_replaced_gate(stack, new_python, merged, started):
    run, _, _, data, *_ = stack
    run([pull(reopened(new_python))])
    assert (data / "merged.txt").exists() is merged
    assert (data / "started.txt").exists() is started


@pytest.mark.parametrize("zone", ["UTC", "Europe/Warsaw"])
@pytest.mark.parametrize(
    ("failure_at", "success_at", "expected"),
    [
        ("2026-10-25T02:59:00+02:00", "2026-10-25T02:05:00+01:00", "green"),
        ("2026-10-25T02:05:00+01:00", "2026-10-25T02:59:00+02:00", "red"),
        ("2026-10-25T01:00:00Z", "2026-10-25T02:00:00+01:00", "red"),
    ],
    ids=["success-newer", "failure-newer", "same-instant"],
)
def test_failure_start_times_are_compared_as_instants(zone, failure_at, success_at, expected):
    checks = [job("python", "failure", failure_at), job("python", "success", success_at)]
    script = "& $env:MLC_CI_COLOUR -Checks ($env:MLC_CHECKS | ConvertFrom-Json) -Workflow CI"
    env = os.environ | {
        "TZ": zone,
        "MLC_CI_COLOUR": str(AGENTS / "ci-colour.ps1"),
        "MLC_CHECKS": json.dumps(checks),
    }
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == expected
