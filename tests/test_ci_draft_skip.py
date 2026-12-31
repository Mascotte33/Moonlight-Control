import re
from pathlib import Path

import pytest
import yaml

CI = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
PR_JOBS = ("python-tests", "ansible", "ansible-converge", "ansible-role")


FEATURE_DOCS = CI.parent / "feature-docs.yml"


def _group(workflow, draft, run_id, number=574):
    template = yaml.safe_load(workflow.read_text())["concurrency"]["group"]
    context = {
        "github.event.pull_request.draft": draft,
        "github.event.pull_request.number": number,
        "github.run_id": run_id,
        "github.ref": f"refs/pull/{number}/merge",
    }

    def expand(match):
        expression = match[1].replace("&&", " and ").replace("||", " or ")
        for name, value in context.items():
            expression = expression.replace(name, repr(value))
        functions = {"format": lambda text, *args: text.format(*args)}
        return str(eval(expression, {"__builtins__": {}}, functions))  # noqa: S307 repo file

    return re.sub(r"\$\{\{(.*?)\}\}", expand, template)


@pytest.mark.parametrize("workflow", [CI, FEATURE_DOCS], ids=lambda p: p.name)
def test_a_draft_run_never_shares_the_group_of_a_ready_run(workflow):
    ready = _group(workflow, draft=False, run_id=52811841935)
    draft = _group(workflow, draft=True, run_id=52811841950)
    assert draft != ready
    assert draft != _group(workflow, draft=True, run_id=52811841951)


@pytest.mark.parametrize("workflow", [CI, FEATURE_DOCS], ids=lambda p: p.name)
def test_two_ready_runs_of_one_pr_replace_each_other(workflow):
    assert yaml.safe_load(workflow.read_text())["concurrency"]["cancel-in-progress"] is True
    first = _group(workflow, draft=False, run_id=1)
    assert first == _group(workflow, draft=False, run_id=2)
    assert first != _group(workflow, draft=False, run_id=3, number=575)


def _ci():
    return yaml.safe_load(CI.read_text())


READY_PR_IF = "github.event_name == 'pull_request' && !github.event.pull_request.draft"
PUSH_IF = "github.event_name == 'push'"
GATE_IF = f"always() && {READY_PR_IF}"


def test_ci_listens_for_ready_for_review_and_pushes_to_a_pr():
    wf = _ci()
    on = wf.get("on") or wf[True]
    assert on["pull_request"]["types"] == ["opened", "synchronize", "reopened", "ready_for_review"]
    assert on["push"] == {"branches": ["main"]}


@pytest.mark.parametrize("job", PR_JOBS)
def test_pr_jobs_run_only_for_a_ready_pull_request(job):
    assert _ci()["jobs"][job]["if"] == READY_PR_IF


def test_main_gets_only_a_smoke_job():
    jobs = _ci()["jobs"]
    assert [name for name, job in jobs.items() if job["if"] == PUSH_IF] == ["smoke"]
    assert {job["if"] for job in jobs.values()} == {READY_PR_IF, PUSH_IF, GATE_IF}
    assert [name for name, job in jobs.items() if job["if"] == GATE_IF] == ["python"]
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
