import json
import os
import subprocess

import pytest
from test_fallback_usage import CLAUDE, FAKE, SCRIPT, event, run, without
from test_functional_ci_token_fallback_452 import FALLBACK, MAIN, evaluate, render
from workflow_steps import step

BOTH = pytest.mark.parametrize("name", ["review", "functional-test"])
BRANCH = "${{ github.event.repository.default_branch }}"


def usage_outputs(tmp_path, name, output, token=FAKE, claude=CLAUDE, git=f'cat "{SCRIPT}"'):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool, body in {"git": f"#!/bin/sh\n{git}\n", "claude": claude}.items():
        (bindir / tool).write_text(body)
        (bindir / tool).chmod(0o755)
    (tmp_path / "output").write_text(output)
    written = tmp_path / "github_output"
    written.touch()
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "STUB": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(written),
        "CLAUDE_CODE_OAUTH_TOKEN": token,
    }
    command = step(name, "usage")["run"].replace(BRANCH, "main")
    argv = ["bash", "-e", "-c", command]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603 - workflow step with stubbed git and claude
    assert FAKE not in done.stdout + done.stderr + written.read_text()
    return dict(line.split("=", 1) for line in written.read_text().splitlines())


def retry_starts(name, outputs, missing="true"):
    values = {
        "!cancelled()": True,
        "steps.check.outputs.missing": missing,
        "steps.usage.outputs.allowed": outputs.get("allowed", ""),
    }
    return bool(evaluate(step(name, "retry")["if"], values))


@BOTH
@pytest.mark.parametrize(
    ("five", "seven", "starts"),
    [(0.79, 0.79, True), (0.80, 0.1, False), (0.1, 0.80, False), (0.7999, 0.7999, True)],
)
def test_retry_starts_only_below_the_cap(tmp_path, name, five, seven, starts):
    outputs = usage_outputs(tmp_path, name, event(five, seven))
    assert retry_starts(name, outputs) is starts
    assert not retry_starts(name, outputs, missing="false")


@BOTH
def test_without_the_secret_the_retry_starts_on_the_main_token(tmp_path, name):
    outputs = usage_outputs(tmp_path, name, event(1, 1), token="")
    assert retry_starts(name, outputs)
    token = step(name, "retry")["with"]["claude_code_oauth_token"]
    assert render(token, {FALLBACK: "", MAIN: "main"}) == "main"
    assert not (tmp_path / "args").exists()


@BOTH
def test_script_missing_on_the_default_branch_skips_the_retry(tmp_path, name):
    outputs = usage_outputs(tmp_path, name, event(0.1, 0.1), git="exit 128")
    assert outputs == {}
    assert not retry_starts(name, outputs)


@BOTH
def test_refused_token_skips_the_retry(tmp_path, name):
    refused = json.dumps({"type": "result", "is_error": True, "api_error_status": 401})
    outputs = usage_outputs(tmp_path, name, refused)
    assert outputs == {"allowed": "false"}
    assert not retry_starts(name, outputs)


def test_missing_status_still_applies_the_cap(tmp_path):
    low, high = tmp_path / "low", tmp_path / "high"
    low.mkdir()
    high.mkdir()
    bare = json.loads(without("rate_limit_info", "status"))
    assert run(low, json.dumps(bare))[0] == "allowed=true\n"
    bare["rate_limit_info"]["unifiedWindows"]["seven_day"]["utilization"] = 0.8
    out, log = run(high, json.dumps(bare))
    assert out == "allowed=false\n"
    assert "at or above 0.8" in log


def test_output_that_is_not_utf8_is_unreadable_not_a_crash(tmp_path):
    out, log = run(tmp_path, claude="#!/bin/sh\nprintf '\\377\\376{\\n'\n")
    assert out == "allowed=false\n"
    assert "utilization cannot be read" in log
