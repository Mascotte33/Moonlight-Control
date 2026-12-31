import json
import os
import subprocess

import pytest
from postman_helpers import AGENTS, PWSH
from test_ci_draft_skip import CI, FEATURE_DOCS, _group

TRIGGERS = [
    (draft, run_id, number)
    for draft in (True, False)
    for run_id in (52811841935, 52811841950)
    for number in (534, 575)
]


def test_feature_docs_splits_the_group_exactly_as_ci_does():
    def partition(workflow):
        groups = [_group(workflow, *trigger) for trigger in TRIGGERS]
        return [[a == b for b in groups] for a in groups]

    assert partition(FEATURE_DOCS) == partition(CI)


def test_no_feature_docs_group_is_shared_with_ci():
    ours = {_group(FEATURE_DOCS, *trigger) for trigger in TRIGGERS}
    theirs = {_group(CI, *trigger) for trigger in TRIGGERS}
    assert not ours & theirs


@pytest.mark.parametrize("draft_first", [True, False], ids=["draft-first", "ready-first"])
def test_the_pr_534_pair_of_runs_does_not_cancel(draft_first):
    pair = [(True, 52811841950, 534), (False, 52811841935, 534)]
    if not draft_first:
        pair.reverse()
    first, second = (_group(FEATURE_DOCS, *run) for run in pair)
    assert first != second


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize(
    ("replacement", "colour"),
    [("SKIPPED", "red"), ("SUCCESS", "green")],
)
def test_cancelled_feature_docs_is_replaced_only_by_a_run_that_ran(replacement, colour):
    checks = [
        {
            "name": "feature-docs",
            "workflowName": "Feature docs",
            "conclusion": conclusion,
            "startedAt": started,
        }
        for conclusion, started in (
            ("CANCELLED", "2026-12-30T10:00:00Z"),
            (replacement, "2026-12-30T10:00:01Z"),
        )
    ]
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "& $env:MLC_CI_COLOUR -Checks ($env:MLC_CHECKS | ConvertFrom-Json)",
        ],
        capture_output=True,
        text=True,
        env=os.environ
        | {"MLC_CI_COLOUR": str(AGENTS / "ci-colour.ps1"), "MLC_CHECKS": json.dumps(checks)},
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == colour
