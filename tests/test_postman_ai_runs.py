import json
import time

import pytest
from postman_helpers import PWSH, ROOT, pr

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

HEAD = "c8e9de17" * 5


def stamp(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def waiting_pr(green_for):
    view = pr(head=HEAD)
    view["statusCheckRollup"][0]["completedAt"] = stamp(green_for)
    return view


def ai_run(status, conclusion="", head=HEAD):
    title = f"Independent review {head}"
    return {"status": status, "conclusion": conclusion, "displayTitle": title}


def rerun(stack, runs, green_for):
    run, _, inbox, data, *_ = stack
    (data / "ai-runs.json").write_text(json.dumps(runs))
    run([waiting_pr(green_for)])
    run([waiting_pr(green_for)])
    ids = (data / "rerun.txt").read_text().split() if (data / "rerun.txt").exists() else []
    return ids, [m.split(" | ")[2] for m in inbox()]


@pytest.mark.parametrize("status", ["queued", "in_progress"])
def test_live_run_named_after_the_head_blocks_the_rerun(stack, status):
    runs = [ai_run("completed", "success"), ai_run(status)]
    assert rerun(stack, runs, 7200) == ([], [])


def test_finished_runs_without_a_verdict_rerun_ci_once(stack):
    assert rerun(stack, [ai_run("completed", "success")], 30) == (["7"], ["STALLED"])


@pytest.mark.parametrize(
    "runs",
    [[], [ai_run("completed", "skipped")], [ai_run("in_progress", head="f" * 40)]],
    ids=["none", "skipped", "other-head"],
)
def test_runs_that_never_started_wait_from_ci_green(stack, runs):
    assert rerun(stack, runs, 30) == ([], [])
    assert rerun(stack, runs, 7200) == (["7"], ["STALLED"])


@pytest.mark.parametrize("workflow", ["functional-test.yml", "review.yml"])
def test_run_name_written_by_each_workflow_is_found(stack, workflow):
    text = (ROOT / ".github" / "workflows" / workflow).read_text()
    line = next(x for x in text.splitlines() if x.startswith("run-name: "))
    title = line.removeprefix("run-name: ").replace(
        "${{ github.event.workflow_run.head_sha }}", HEAD
    )
    assert title.endswith(f" {HEAD}")
    runs = [{"status": "in_progress", "conclusion": "", "displayTitle": title}]
    assert rerun(stack, runs, 7200) == ([], [])


def test_malformed_run_rows_do_not_hide_the_live_one(stack):
    runs = [{}, "noise", {"displayTitle": None}, ai_run("in_progress")]
    assert rerun(stack, runs, 7200) == ([], [])


@pytest.mark.parametrize("green_for,messages", [(30, []), (7200, ["STALLED"])])
def test_failed_run_listing_reruns_nothing_until_it_answers(stack, green_for, messages):
    run, _, inbox, data, *_ = stack
    (data / "ai-runs.json").unlink()
    run([waiting_pr(green_for)])
    run([waiting_pr(green_for)])
    assert not (data / "rerun.txt").exists()
    assert [m.split(" | ")[2] for m in inbox()] == messages
    (data / "ai-runs.json").write_text("[]")
    run([waiting_pr(7200)])
    assert (data / "rerun.txt").read_text().split() == ["7"]
