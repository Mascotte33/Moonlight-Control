import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
import test_require_test_verdict as base

ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "scripts" / "agents" / "builder-status.sh"
REVIEW = ROOT / "scripts" / "ci" / "require-review-verdict.sh"

FAILING_GH = """#!/usr/bin/env bash
case "$1 $2" in
  "api "*) echo '[]' | jq -r "${@: -1}" ;;
  "pr comment") echo "gh: HTTP 403 comment refused" >&2; exit 1 ;;
esac
"""


def _status(tmp_path, content):
    line = json.dumps(
        {
            "type": "assistant",
            "session_id": "s" * 36,
            "parent_tool_use_id": None,
            "message": {
                "id": "msg_" + "a" * 40,
                "model": "claude-sonnet-5-5",
                "usage": {"input_tokens": 1, "output_tokens": 2},
                "content": content,
            },
        },
        separators=(",", ":"),
    )
    (tmp_path / "mlc-builder-7.log").write_text(f"START 100\n{line}\n", encoding="utf-8")
    env = {**os.environ, "HOME": str(tmp_path)}
    out = subprocess.run(  # noqa: S603, S607 - fixed script path
        ["/bin/bash", str(STATUS)], env=env, capture_output=True, text=True, check=True
    ).stdout
    last = next(line for line in out.splitlines() if line.startswith("LAST 7 "))
    return len(line), json.loads(last.removeprefix("LAST 7 ")), out


def test_builder_status_keeps_activity_and_shortens_line(tmp_path):
    content = [
        {"type": "text", "text": "ś" * 1000},
        {
            "type": "tool_use",
            "name": "Bash",
            "input": {"command": "uv run pytest -q " + "y" * 1000},
        },
    ]
    full, last, out = _status(tmp_path, content)
    items = last["message"]["content"]
    assert items[0]["type"] == "text"
    assert items[0]["text"] == "ś" * 300
    assert items[1]["name"] == "Bash"
    assert items[1]["input"]["command"].startswith("uv run pytest -q ")
    assert len(json.dumps(last)) < full / 2
    assert "TURNS 7 1" in out


def test_builder_status_unparseable_last_line_still_reports(tmp_path):
    (tmp_path / "mlc-builder-7.log").write_text(
        'START 100\n{"type":"assistant", broken\n', encoding="utf-8"
    )
    env = {**os.environ, "HOME": str(tmp_path)}
    out = subprocess.run(  # noqa: S603, S607 - fixed script path
        ["/bin/bash", str(STATUS)], env=env, capture_output=True, text=True, check=True
    ).stdout
    assert "TURNS 7 1" in out
    assert "LAST 7 {}" in out


def _run_failing(tmp_path, script, args):
    gh = tmp_path / "gh"
    gh.write_text(FAILING_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r"}
    return subprocess.run(  # noqa: S603, S607 - fixed script path, stubbed gh
        ["/bin/bash", str(script), "7", base.HEAD, *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_review_fallback_failure_still_shows_error(tmp_path):
    r = _run_failing(tmp_path, REVIEW, ["failure"])
    assert r.returncode != 0
    assert "HTTP 403 comment refused" in r.stderr


def test_test_fallback_failure_still_shows_error(tmp_path):
    r = _run_failing(tmp_path, base.SCRIPT, ["failure"])
    assert r.returncode != 0
    assert "HTTP 403 comment refused" in r.stderr


@pytest.mark.parametrize(
    ("script", "outcome", "summary"),
    [
        (REVIEW, "failure", "posted fallback CHANGES-REQUESTED for "),
        (base.SCRIPT, "failure", "posted fallback INFRA for "),
        (base.SCRIPT, "bot-head", "posted bot-head FAIL for "),
    ],
)
def test_successful_fallback_comment_prints_only_summary(tmp_path, script, outcome, summary):
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/usr/bin/env bash\ncase "$1 $2" in\n"api "*) echo;;\n"pr view") echo OPEN;;\n'
        '"pr comment") echo https://github.com/o/r/pull/7#issuecomment-1;;\nesac\n'
    )
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r"}
    r = subprocess.run(  # noqa: S603, S607 - fixed script path, stubbed gh
        ["/bin/bash", str(script), "7", base.HEAD, outcome],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "issuecomment" not in r.stdout
    assert r.stdout.strip() == summary + base.HEAD
