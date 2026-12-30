import json
import os
import shutil
import subprocess

import pytest
import test_phase_close as base
from postman_helpers import PWSH

pytestmark = pytest.mark.skipif(os.name == "nt", reason="fake gh needs a shebang")

SENTINEL = "ghs_functional489token"
FAIL = """
marker = data / "fail"
if marker.exists() and " ".join(args).startswith(marker.read_text()):
    sys.stderr.write("HTTP 403: refused " + marker.read_text() + chr(10))
    sys.exit(1)
"""


@pytest.fixture
def failing(tmp_path, monkeypatch):
    start = "args = sys.argv[1:]\n"
    assert start in base.FAKE_GH
    monkeypatch.setattr(base, "FAKE_GH", base.FAKE_GH.replace(start, start + FAIL))
    monkeypatch.setenv("GH_TOKEN", SENTINEL)
    return lambda command: (tmp_path / "fail").write_text(command)


@pytest.mark.parametrize(
    ("command", "named", "branches"),
    [
        ("api --paginate --slurp repos/Mascotte33/Moonlight-Control/issues", "api --paginate", []),
        ("api --paginate --slurp repos/Mascotte33/Moonlight-Control/pulls", "api --paginate", []),
        ("issue create", "issue create", []),
        ("pr create", "pr create", ["claude/issue-902"]),
    ],
)
def test_every_failing_gh_call_shows_its_stderr_and_no_token(
    tmp_path, capfd, failing, command, named, branches
):
    failing(command)
    with pytest.raises(subprocess.CalledProcessError):
        base.close_with_pr(tmp_path)
    log = "".join(capfd.readouterr())
    assert f"gh {named} failed: HTTP 403: refused {command}" in log
    assert SENTINEL not in log
    origin = tmp_path / "origin.git"
    assert (
        base.git(tmp_path, f"--git-dir={origin}", "branch", "--list", "claude/*").split()
        == branches
    )


def test_failed_issue_edit_after_the_comment_shows_both_errors(tmp_path, capfd, failing):
    (tmp_path / "no-prs").touch()
    failing("issue edit")
    with pytest.raises(subprocess.CalledProcessError):
        base.close_with_pr(tmp_path)
    log = "".join(capfd.readouterr())
    assert "gh pr create failed: GraphQL" in log
    assert "gh issue edit failed: HTTP 403: refused issue edit" in log
    assert SENTINEL not in log
    assert len(base.lines(tmp_path / "comments.jsonl")) == 1


@pytest.mark.parametrize(
    "shell",
    [
        pytest.param(
            ["bash", "-c"],
            id="bash",
            marks=pytest.mark.skipif(shutil.which("bash") is None, reason="bash not installed"),
        ),
        pytest.param(
            [PWSH, "-NoProfile", "-Command"],
            id="pwsh",
            marks=pytest.mark.skipif(PWSH is None, reason="pwsh not installed"),
        ),
    ],
)
def test_the_commented_command_opens_the_same_pr_when_pasted_into_a_shell(tmp_path, shell):
    (tmp_path / "no-prs").touch()
    with pytest.raises(subprocess.CalledProcessError):
        base.close_with_pr(tmp_path)
    [comment] = base.lines(tmp_path / "comments.jsonl")
    command = comment[-1].split("```\n")[1]
    (tmp_path / "no-prs").unlink()
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(  # noqa: S603 - the command the script wrote, against the fake gh
        [*shell, command], check=True, capture_output=True, encoding="utf-8", env=env
    )
    assert done.stdout.strip() == "https://example.test/pull/77"
    [pr] = base.lines(tmp_path / "prs.jsonl")
    opts = dict(zip(pr[:-1], pr[1:], strict=False))
    assert opts["--head"] == "claude/issue-902"
    assert opts["--title"] == "Phase 5 close-out: report and README (#902)"
    assert opts["--body"] == (
        "Report files and the generated README section for phase 5, written by "
        "`scripts/ci/phase-close.py` without an agent.\n\nCloses #902\n"
    )
    assert "--draft" in pr
    assert json.dumps(pr).count("--label") == 1
