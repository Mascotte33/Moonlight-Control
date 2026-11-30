from pathlib import Path

import pytest
import yaml
from test_ai_job_triggers import evaluate

CI = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
PR_JOBS = ("python", "ansible", "ansible-role")


def _ci():
    return yaml.safe_load(CI.read_text())


def _pr(draft, action="synchronize"):
    return {
        "github": {
            "event_name": "pull_request",
            "event": {"action": action, "pull_request": {"number": 7, "draft": draft}},
        }
    }


PUSH_MAIN = {"github": {"event_name": "push", "event": {}, "ref": "refs/heads/main"}}


def test_ci_listens_for_ready_for_review_and_pushes_to_a_pr():
    wf = _ci()
    on = wf.get("on") or wf[True]
    assert on["pull_request"]["types"] == ["opened", "synchronize", "reopened", "ready_for_review"]
    assert on["push"] == {"branches": ["main"]}


@pytest.mark.parametrize("job", PR_JOBS)
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
def test_pr_jobs_skip_every_draft_event(job, action):
    assert not evaluate(_ci()["jobs"][job]["if"], _pr(True, action))


@pytest.mark.parametrize("job", PR_JOBS)
@pytest.mark.parametrize("action", ["ready_for_review", "synchronize", "opened", "reopened"])
def test_pr_jobs_run_when_ready_and_on_fix_round_pushes(job, action):
    assert evaluate(_ci()["jobs"][job]["if"], _pr(False, action))


@pytest.mark.parametrize("job", PR_JOBS)
def test_full_suite_does_not_run_again_on_main(job):
    assert not evaluate(_ci()["jobs"][job]["if"], PUSH_MAIN)


def test_main_gets_only_a_smoke_job():
    jobs = _ci()["jobs"]
    ran = [name for name, job in jobs.items() if evaluate(job["if"], PUSH_MAIN)]
    assert ran == ["smoke"]
    assert not evaluate(jobs["smoke"]["if"], _pr(False))
    runs = [s.get("run") for s in jobs["smoke"]["steps"]]
    assert "uv sync --locked" in runs
    assert any(r and r.startswith("uv run python -c") and "mlc.agent.app" in r for r in runs)


def test_smoke_imports_every_console_script_module():
    pyproject = (CI.parents[2] / "pyproject.toml").read_text()
    smoke = next(
        s["run"] for s in _ci()["jobs"]["smoke"]["steps"] if "python -c" in s.get("run", "")
    )
    modules = [
        line.split('"')[1].split(":")[0]
        for line in pyproject.splitlines()
        if line.startswith("mlc-")
    ]
    assert modules
    assert all(m in smoke for m in modules)


def test_concurrency_cancel_is_kept_and_draft_runs_cannot_cancel_a_ready_run():
    conc = _ci()["concurrency"]
    assert conc["cancel-in-progress"] is True
    group = conc["group"]
    assert "format('draft-{0}', github.run_id)" in group
    assert group.index("github.event.pull_request.draft") < group.index(
        "github.event.pull_request.number"
    )


def test_every_job_is_gated():
    assert all("if" in job for job in _ci()["jobs"].values())
