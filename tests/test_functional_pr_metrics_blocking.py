import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "pr_metrics", Path(__file__).parents[1] / "scripts" / "ci" / "pr-metrics.py"
)
pr_metrics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pr_metrics)

INFO = {"number": 7, "title": "Add thing", "merged_at": "2026-11-23T10:00:00Z", "labels": []}


def run(name, conclusion, at):
    return {"name": name, "conclusion": conclusion, "created_at": at}


def comment(body):
    return {"body": body, "user": {"type": "Bot"}}


CI = [run("CI", "success", "1")]


def count(body):
    return pr_metrics.summarize(INFO, CI, [comment(body)])["blocking_findings"]


@pytest.mark.parametrize(
    "body",
    [
        "**BLOCKING** x\nREVIEW: CHANGES-REQUESTED",
        "[BLOCKING] x\nREVIEW: CHANGES-REQUESTED",
        "1. BLOCKING: x\nREVIEW: CHANGES-REQUESTED",
        "- BLOCKING (a.py:3) x\nREVIEW: CHANGES-REQUESTED",
    ],
)
def test_common_blocking_formats_count_once(body):
    assert count(body) == 1


@pytest.mark.parametrize(
    "body",
    [
        "**NON-BLOCKING** x\nREVIEW: APPROVE",
        "[NON-BLOCKING] x\nREVIEW: APPROVE",
        "NON-BLOCKING: x\nNON-BLOCKING: y\nREVIEW: APPROVE",
        "UNBLOCKING x\nREVIEW: APPROVE",
    ],
)
def test_non_blocking_formats_count_zero(body):
    assert count(body) == 0


def test_comment_without_review_marker_is_ignored():
    assert count("BLOCKING: x") == 0


def test_blocking_in_non_review_comment_not_added_to_review_comment():
    comments = [comment("BLOCKING: x"), comment("BLOCKING: y\nREVIEW: CHANGES-REQUESTED")]
    assert pr_metrics.summarize(INFO, CI, comments)["blocking_findings"] == 1


def test_blocking_finding_still_triggers_retro():
    row = pr_metrics.summarize(INFO, CI, [comment("BLOCKING: a\nREVIEW: CHANGES-REQUESTED")])
    assert row["needs_retro"] is True
