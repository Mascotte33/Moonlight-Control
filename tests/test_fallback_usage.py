import copy
import json
import os
import subprocess
import sys

import pytest
import test_require_test_verdict as verdicts
from workflow_steps import ROOT, step, steps

SCRIPT = ROOT / "scripts" / "ci" / "fallback-usage.py"
FAKE = "not-a-real-token-509"
REAL = json.loads(
    '{"type":"rate_limit_event","rate_limit_info":{"status":"allowed","resetsAt":1798570800,'
    '"rateLimitType":"five_hour","overageStatus":"rejected","overageDisabledReason":'
    '"org_level_disabled","isUsingOverage":false,"unifiedWindows":{"five_hour":{"utilization":0.28,'
    '"resetsAt":1798570800,"status":"allowed"},"seven_day":{"utilization":0.39,"resetsAt":'
    '1798970400,"status":"allowed"}},"usageScopes":{"others":{}}},"uuid":'
    '"a45d7136-5153-45f9-a2dc-14346dd330fa","session_id":"f34c670d-7714-40b2-8af0-87b468d7f340",'
    '"written_at":"2026-12-29T14:28:31.351Z"}'
)
CLAUDE = """#!/usr/bin/env bash
printf '%s\\n' "$@" > "$STUB/args"
env > "$STUB/env"
ls -A > "$STUB/files"
echo "$CLAUDE_CODE_OAUTH_TOKEN" >&2
echo "$CLAUDE_CODE_OAUTH_TOKEN"
cat "$STUB/output"
exit "${STUB_EXIT:-0}"
"""


def event(five=0.28, seven=0.39, **info):
    got = copy.deepcopy(REAL)
    windows = got["rate_limit_info"]["unifiedWindows"]
    windows["five_hour"]["utilization"] = five
    windows["seven_day"]["utilization"] = seven
    got["rate_limit_info"].update(info)
    return json.dumps(got)


def without(*path):
    got = copy.deepcopy(REAL)
    parent = got
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]
    return json.dumps(got)


def replaced(value, *path):
    got = copy.deepcopy(REAL)
    parent = got
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    return json.dumps(got)


def run(tmp_path, output="", token=FAKE, claude=CLAUDE, script=SCRIPT, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if claude:
        (bindir / "claude").write_text(claude)
        (bindir / "claude").chmod(0o755)
    (tmp_path / "output").write_text(output)
    out = tmp_path / "github_output"
    env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "STUB": str(tmp_path),
        "GITHUB_OUTPUT": str(out),
        "CLAUDE_CODE_OAUTH_TOKEN": token,
        **extra,
    }
    argv = [sys.executable, "-I", str(script)]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=True)  # noqa: S603 - fixed script, stubbed claude
    assert FAKE not in done.stdout + done.stderr + out.read_text()
    return out.read_text(), done.stdout


@pytest.mark.parametrize(
    ("five", "seven", "allowed"),
    [
        (0.79, 0.79, "true"),
        (0, 0, "true"),
        (0.80, 0.10, "false"),
        (0.10, 0.80, "false"),
        (0.79, 0.80, "false"),
        (0.80, 0.79, "false"),
        (1, 0.10, "false"),
        (0.10, 1.2, "false"),
    ],
)
def test_second_account_is_used_only_below_the_cap_on_both_windows(tmp_path, five, seven, allowed):
    out, log = run(tmp_path, event(five, seven))
    assert out == f"allowed={allowed}\n"
    assert f"five_hour {five}, seven_day {seven}" in log
    assert ("at or above 0.8" in log) is (allowed == "false")


UNREADABLE = {
    "nothing": "",
    "no event": '{"type":"result","is_error":true,"api_error_status":401}',
    "cut line": event()[:200],
    "event is a list": "[1]",
    "no info": without("rate_limit_info"),
    "info is text": replaced("allowed", "rate_limit_info"),
    "no windows": without("rate_limit_info", "unifiedWindows"),
    "windows is a list": replaced([], "rate_limit_info", "unifiedWindows"),
    "no five_hour": without("rate_limit_info", "unifiedWindows", "five_hour"),
    "no seven_day": without("rate_limit_info", "unifiedWindows", "seven_day"),
    "window is a number": replaced(0.1, "rate_limit_info", "unifiedWindows", "seven_day"),
    "no utilization": without("rate_limit_info", "unifiedWindows", "seven_day", "utilization"),
    "text": event(seven="0.1"),
    "null": event(five=None),
    "bool": event(seven=False),
    "nan": event(five=float("nan")),
    "negative": event(seven=-0.1),
    "last event unreadable": event() + "\n" + event(seven=None),
}


@pytest.mark.parametrize("output", UNREADABLE.values(), ids=UNREADABLE)
def test_unreadable_utilization_keeps_the_second_account_unused(tmp_path, output):
    out, log = run(tmp_path, output)
    assert out == "allowed=false\n"
    assert "utilization cannot be read" in log


def test_infinite_utilization_counts_as_over_the_cap(tmp_path):
    assert run(tmp_path, event(five=float("inf")))[0] == "allowed=false\n"


def test_rejected_login_is_not_used(tmp_path):
    out, log = run(tmp_path, event(status="rejected"))
    assert out == "allowed=false\n"
    assert "at its limit" in log


def test_last_event_decides_and_other_lines_are_ignored(tmp_path):
    output = f"noise\n{event(0.9, 0.9)}\n[]\n{event(0.5, 0.5)}\n"
    assert run(tmp_path, output)[0] == "allowed=true\n"


def test_event_counts_when_the_request_itself_fails(tmp_path):
    assert run(tmp_path, event(0.9), STUB_EXIT="1")[0] == "allowed=false\n"


def test_missing_claude_keeps_the_second_account_unused(tmp_path):
    out, log = run(tmp_path, claude=None)
    assert out == "allowed=false\n"
    assert log == (
        "::warning title=Fallback login not used::"
        "the claude CLI is not installed, the second account was not checked\n"
    )


def test_claude_that_cannot_start_is_not_reported_as_missing(tmp_path):
    out, log = run(tmp_path, claude="#!/no/such/interpreter\n")
    assert out == "allowed=false\n"
    assert "utilization cannot be read" in log
    assert "not installed" not in log


def test_missing_claude_without_a_fallback_secret_still_allows_the_retry(tmp_path):
    out, log = run(tmp_path, claude=None, token="")
    assert out == "allowed=true\n"
    assert "the main login is used again" in log


def test_request_has_no_tools_settings_or_mcp_and_one_turn(tmp_path):
    run(tmp_path, event())
    args = (tmp_path / "args").read_text().splitlines()
    for flag in ("--tools=", "--setting-sources=", "--strict-mcp-config"):
        assert args.count(flag) == 1
    assert args.count("--max-turns") == 1
    assert args[args.index("--max-turns") + 1] == "1"
    assert not [a for a in args if a.startswith(("--mcp-config", "--allowed", "--dangerously"))]


def test_hung_request_is_ended_with_its_children(tmp_path):
    quick = tmp_path / "quick.py"
    quick.write_text(SCRIPT.read_text().replace("TIMEOUT = 60", "TIMEOUT = 1"))
    hang = "#!/usr/bin/env bash\nsleep 300 &\nsleep 300\n"
    out, log = run(tmp_path, claude=hang, script=quick)
    assert out == "allowed=false\n"
    assert "utilization cannot be read" in log


def test_without_a_fallback_secret_no_request_is_sent(tmp_path):
    out, log = run(tmp_path, event(1, 1), token="")
    assert out == "allowed=true\n"
    assert "the main login is used again" in log
    assert not (tmp_path / "args").exists()


def test_request_carries_the_token_only_in_its_environment(tmp_path):
    others = {
        "ANTHROPIC_API_KEY": "other-login",
        "ANTHROPIC_AUTH_TOKEN": "other-login",
        "ANTHROPIC_BASE_URL": "other-login",
        "GH_TOKEN": "other-login",
    }
    run(tmp_path, event(), **others)
    assert FAKE not in (tmp_path / "args").read_text()
    env = (tmp_path / "env").read_text()
    assert f"CLAUDE_CODE_OAUTH_TOKEN={FAKE}\n" in env
    assert "other-login" not in env
    assert (tmp_path / "files").read_text() == ""


@pytest.mark.parametrize("name", ["review", "functional-test"])
def test_usage_is_read_between_the_missing_verdict_and_the_retry(name):
    usage, retry = step(name, "usage"), step(name, "retry")
    order = [s.get("id") for s in steps(name)]
    assert order.index("check") < order.index("usage") < order.index("retry")
    assert retry["if"] == f"{usage['if']} && steps.usage.outputs.allowed == 'true'"
    assert usage["continue-on-error"] is True
    assert usage["env"] == {
        "CLAUDE_CODE_OAUTH_TOKEN": "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN_FALLBACK }}"
    }


@pytest.mark.parametrize("name", ["review", "functional-test"])
def test_usage_step_runs_the_default_branch_script(tmp_path, name):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "git").write_text(f'#!/bin/sh\necho "$@" > "$STUB/git"\ncat "{SCRIPT}"\n')
    (bindir / "git").chmod(0o755)
    (bindir / "claude").write_text(CLAUDE)
    (bindir / "claude").chmod(0o755)
    (tmp_path / "output").write_text(event(0.1, 0.8))
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "STUB": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "CLAUDE_CODE_OAUTH_TOKEN": FAKE,
    }
    branch = "${{ github.event.repository.default_branch }}"
    command = step(name, "usage")["run"].replace(branch, "main")
    argv = ["bash", "-e", "-c", command]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=True)  # noqa: S603 - workflow step with stubbed git and claude
    assert (tmp_path / "git").read_text() == "show origin/main:scripts/ci/fallback-usage.py\n"
    assert (tmp_path / "out").read_text() == "allowed=false\n"
    assert FAKE not in done.stdout + done.stderr


def postman_reads(tmp_path, body, kind):
    comments = tmp_path / "comment.json"
    comments.write_text(json.dumps([{"user": {"login": "github-actions[bot]"}, "body": body}]))
    reader = ROOT / "scripts" / "agents" / "verdict.ps1"
    command = (
        f"& '{reader}' (Get-Content -Raw '{comments}' | ConvertFrom-Json) {kind} {verdicts.HEAD}"
    )
    argv = ["pwsh", "-NoProfile", "-Command", command]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=True)  # noqa: S603 - fixed script and fixture
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("script", "start"),
    [("require-review-verdict.sh", "REVIEW"), ("require-test-verdict.sh", "FUNCTIONAL-TEST")],
)
def test_skipped_retry_ends_without_a_passed_verdict(tmp_path, monkeypatch, script, start):
    monkeypatch.setattr(verdicts, "SCRIPT", ROOT / "scripts" / "ci" / script)
    monkeypatch.setenv("STUB_STATUSES", str(tmp_path / "statuses"))
    body = verdicts.run(tmp_path, [], "skipped")
    assert body.startswith(f"{start}: INFRA (")
    posted = (tmp_path / "statuses").read_text()
    assert "state=failure" in posted
    assert "state=success" not in posted
    assert "the second attempt was not started" in body
    assert postman_reads(tmp_path, body, "review" if start == "REVIEW" else "test") == "INFRA"
