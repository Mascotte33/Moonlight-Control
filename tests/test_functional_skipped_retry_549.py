import os
import subprocess

import pytest
import test_require_test_verdict as verdicts
from test_fallback_usage import CLAUDE, FAKE, SCRIPT, event
from test_functional_ci_token_fallback_452 import evaluate, render
from test_functional_fallback_cap_509 import retry_starts
from workflow_steps import ROOT, step, steps

BRANCH = "${{ github.event.repository.default_branch }}"
WHY = {
    "no cli": "the claude CLI is not installed, the second account was not checked",
    "not executable": "the claude CLI is not installed, the second account was not checked",
    "over the cap": "second account: it is at or above 0.8 (five_hour 0.9, seven_day 0.1)",
    "refused": "second account: its utilization cannot be read",
}
NOT_STARTED = (
    "INFRA (the first attempt left no verdict for this head and the second attempt was not started,"
)


def usage_step(tmp_path, name, case):
    bindir = tmp_path / "usage-bin"
    bindir.mkdir()
    (bindir / "git").write_text(f'#!/bin/sh\ncat "{SCRIPT}"\n')
    (bindir / "git").chmod(0o755)
    if case != "no cli":
        (bindir / "claude").write_text(CLAUDE)
        (bindir / "claude").chmod(0o644 if case == "not executable" else 0o755)
    (tmp_path / "output").write_text(event(0.9, 0.1) if case == "over the cap" else "")
    written = tmp_path / "usage_output"
    env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "STUB": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(written),
        "CLAUDE_CODE_OAUTH_TOKEN": FAKE,
    }
    command = step(name, "usage")["run"].replace(BRANCH, "main")
    argv = ["bash", "-e", "-c", command]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=True)  # noqa: S603 - workflow step with stubbed git and claude
    assert FAKE not in done.stdout + done.stderr
    return dict(line.split("=", 1) for line in written.read_text().splitlines()), done.stdout


def outcome_given_to_the_verdict_script(name, retry, agent="failure"):
    values = {
        "steps.gate.outputs.test_action": "agent",
        "steps.retry.outcome": retry,
        "steps.agent.outcome": agent,
    }
    last = [s for s in steps(name) if "steps.retry.outcome" in str(s)]
    assert len(last) == 1
    if name == "review":
        assert last[0]["run"].endswith('"${{ steps.retry.outcome }}"')
        return render("${{ steps.retry.outcome }}", values)
    assert last[0]["run"].rstrip().endswith('"$OUTCOME"')
    return evaluate(last[0]["env"]["OUTCOME"].removeprefix("${{ ").removesuffix(" }}"), values)


@pytest.mark.parametrize(
    ("name", "script"),
    [("review", "require-review-verdict.sh"), ("functional-test", "require-test-verdict.sh")],
)
@pytest.mark.parametrize("case", WHY)
def test_skipped_retry_names_its_reason_and_never_claims_it_ran(
    tmp_path, monkeypatch, name, script, case
):
    outputs, log = usage_step(tmp_path, name, case)
    assert outputs == {"allowed": "false"}
    assert log == f"::warning title=Fallback login not used::{WHY[case]}\n"
    assert not retry_starts(name, outputs)

    outcome = outcome_given_to_the_verdict_script(name, "skipped")
    assert outcome == "skipped"
    monkeypatch.setattr(verdicts, "SCRIPT", ROOT / "scripts" / "ci" / script)
    body = verdicts.run(tmp_path, [], outcome)
    assert NOT_STARTED in body
    assert "finished" not in body
    assert body.splitlines()[0].endswith("outcome: skipped)")


@pytest.mark.parametrize("retry", ["success", "failure", "cancelled"])
@pytest.mark.parametrize(
    ("name", "script", "told"),
    [
        ("review", "require-review-verdict.sh", "the reviewer finished twice without a verdict"),
        ("functional-test", "require-test-verdict.sh", "the tester finished without a verdict"),
    ],
)
def test_retry_that_ran_is_never_called_not_started(
    tmp_path, monkeypatch, name, script, told, retry
):
    monkeypatch.setattr(verdicts, "SCRIPT", ROOT / "scripts" / "ci" / script)
    outcome = outcome_given_to_the_verdict_script(name, retry, agent="skipped")
    body = verdicts.run(tmp_path, [], outcome)
    assert told in body
    assert "not started" not in body


@pytest.mark.parametrize(
    ("script", "verdict"),
    [
        ("require-review-verdict.sh", "REVIEW: APPROVE\n<!-- reviewed-sha: {} -->"),
        ("require-test-verdict.sh", "FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {} -->"),
    ],
)
def test_skipped_retry_posts_nothing_over_a_real_verdict(tmp_path, monkeypatch, script, verdict):
    monkeypatch.setattr(verdicts, "SCRIPT", ROOT / "scripts" / "ci" / script)
    assert verdicts.run(tmp_path, [verdict.format(verdicts.HEAD)], "skipped") is None


def test_claude_is_never_run_when_it_is_not_executable(tmp_path):
    usage_step(tmp_path, "review", "not executable")
    assert not (tmp_path / "args").exists()
    assert os.path.exists(tmp_path / "usage-bin" / "claude")
