import json
import time

import pytest
from postman_helpers import PWSH, pr

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

HEAD = "2446fad3" * 5


def stamp(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def green_pr(green_for, **verdicts):
    view = pr(head=HEAD, **verdicts)
    view["statusCheckRollup"][0]["completedAt"] = stamp(green_for)
    return view


def ai_run(status, conclusion=""):
    return {"status": status, "conclusion": conclusion, "displayTitle": f"Run {HEAD}"}


def reruns(data):
    f = data / "rerun.txt"
    return f.read_text().split() if f.exists() else []


@pytest.mark.parametrize(
    "verdicts",
    [{"review": "INFRA"}, {"test": "INFRA"}],
    ids=["reviewer-infra-tester-running", "tester-infra-reviewer-running"],
)
def test_infra_verdict_does_not_rerun_ci_while_the_other_agent_runs(stack, verdicts):
    run, _, _, data, *_ = stack
    (data / "ai-runs.json").write_text(json.dumps([ai_run("in_progress")]))
    run([green_pr(60, **verdicts)])
    assert reruns(data) == []


def test_one_finished_and_one_never_started_run_rerun_once_after_the_wait(stack):
    run, _, inbox, data, *_ = stack
    (data / "ai-runs.json").write_text("[]")
    run([green_pr(1500, review="APPROVE")])
    assert reruns(data) == [] and inbox() == []
    run([green_pr(1900, review="APPROVE")])
    run([green_pr(1900, review="APPROVE")])
    assert reruns(data) == ["7"]
    assert [m.split(" | ")[2:4] for m in inbox()] == [
        ["STALLED", "CI green but no verdict, CI rerun"]
    ]


def stalls(inbox):
    return [m.split(" | ")[2:4] for m in inbox() if m.split(" | ")[2] == "STALLED"]


def test_infra_rerun_happens_once_after_the_other_agent_finishes(stack):
    run, _, inbox, data, *_ = stack
    view = green_pr(60, review="INFRA")
    (data / "ai-runs.json").write_text(json.dumps([ai_run("in_progress")]))
    run([view])
    run([view])
    assert reruns(data) == []
    (data / "ai-runs.json").write_text(json.dumps([ai_run("completed", "success")]))
    run([view])
    run([view])
    assert reruns(data) == ["7"]
    assert stalls(inbox) == []


def test_infra_with_unlisted_runs_stalls_once_and_reruns_when_the_list_answers(stack):
    run, _, inbox, data, *_ = stack
    (data / "ai-runs.json").unlink(missing_ok=True)
    view = green_pr(1900, test="INFRA")
    run([view])
    run([view])
    assert reruns(data) == []
    assert stalls(inbox) == [
        ["STALLED", "AI runs cannot be listed 30 min after CI went green, nothing rerun"]
    ]
    (data / "ai-runs.json").write_text("[]")
    run([view])
    run([view])
    assert reruns(data) == ["7"]
    assert len(stalls(inbox)) == 1
