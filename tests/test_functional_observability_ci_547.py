import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml"
RENDERER = "scripts/observability/render-alertmanager.py"
CASES = ("", "-crash", "-unset", "-cancel")


def stack_job() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["observability-compose"]


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(  # noqa: S603
        ["git", *identity, *args],  # noqa: S607
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.parametrize("change", ["delete", "rename"])
def test_removing_or_renaming_the_renderer_starts_the_stack(tmp_path: Path, change: str) -> None:
    repo = tmp_path / "repo"
    target = repo / RENDERER
    target.parent.mkdir(parents=True)
    target.write_text("print('render')\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    if change == "delete":
        git(repo, "rm", "-q", RENDERER)
    else:
        git(repo, "mv", RENDERER, "moved.py")
    git(repo, "commit", "-q", "-m", change)
    output = tmp_path / "output"
    output.touch()
    step = next(s for s in stack_job()["steps"] if s.get("id") == "stack")
    subprocess.run(  # noqa: S603
        ["bash", "-e", "-c", step["run"]],  # noqa: S607
        cwd=repo,
        env={**os.environ, "BASE": base, "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    assert output.read_text() == "changed=true\n"


@pytest.mark.parametrize("failing", [CASES, CASES[1:3], CASES[-2:]])
def test_cleanup_with_several_failing_projects_still_tries_all_four(
    tmp_path: Path, failing: tuple[str, ...]
) -> None:
    calls = tmp_path / "calls"
    stub = tmp_path / "docker"
    patterns = "|".join(f"mlc-obs-verify-9-2{case}" for case in failing)
    stub.write_text(
        f'#!/bin/sh\necho "$*" >> {calls}\ncase "$3" in {patterns}) exit 17 ;; esac\nexit 0\n'
    )
    stub.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "MLC_VERIFY_RUN_ID": "9-2",
    }
    done = subprocess.run(  # noqa: S603
        ["bash", "-e", "-c", stack_job()["steps"][-1]["run"]],  # noqa: S607
        env=env,
    )
    assert calls.read_text().splitlines() == [
        f"compose -p mlc-obs-verify-9-2{case} down -v --remove-orphans" for case in CASES
    ]
    assert done.returncode == 1


def test_every_slow_stack_step_keeps_its_own_limit_under_the_job_limit() -> None:
    job = stack_job()
    slow = ("mlc-verify observability ci", "playwright install", "pytest")
    limits = [
        next(s for s in job["steps"] if marker in s.get("run", "")).get("timeout-minutes")
        for marker in slow
    ]
    assert all(limits), dict(zip(slow, limits, strict=True))
    assert sum(limits) < job["timeout-minutes"] <= 15
