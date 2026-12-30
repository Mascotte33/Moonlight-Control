import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"

pwsh = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(pwsh is None, reason="pwsh not installed")

HARNESS = """
param($Script, $Issue, $Round, $Repo)
function gh { Add-Content $env:GH_CALLS "$args"; $env:LABELS }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle)
    Set-Content -Path $env:CAPTURE -Value $ArgumentList[-1]
    Set-Content -Path "$env:CAPTURE.distro" -Value "$FilePath $($ArgumentList[1])"
}
$extra = @{}
if ($Repo) { $extra.Repo = $Repo }
& $Script -Issue $Issue -Round $Round @extra
"""

FAKE_GIT = """#!/bin/bash
echo "$PWD git $*" >> "$LOG"
a="$*"
case "$*" in
  clone*) [ -e "$ROOT_DIR/clone-fails" ] && exit 1; mkdir -p "${@: -1}/.git";;
  *"show origin/main:"*) cat "$REPO_ROOT/${a##*origin/main:}";;
  "worktree add"*) mkdir -p "$5";;
esac
"""


def render(tmp_path, issue, round_=0, repo="", labels=()):
    harness = tmp_path / "h.ps1"
    harness.write_text(HARNESS)
    capture = tmp_path / "cmd.txt"
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(harness),
            str(AGENTS / "start-builder.ps1"),
            str(issue),
            str(round_),
            repo,
        ],
        env={
            **os.environ,
            "CAPTURE": str(capture),
            "GH_CALLS": str(tmp_path / "gh.txt"),
            "LABELS": json.dumps({"labels": [{"name": n} for n in labels]}),
        },
        capture_output=True,
        text=True,
    )
    if not capture.exists():
        raise RuntimeError(result.stderr)
    assert result.returncode == 0, result.stderr
    return capture.read_text().strip().strip('"')


def launch(tmp_path, cmd, clone_fails=False):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if clone_fails:
        (tmp_path / "clone-fails").write_text("")
    claude = (
        '#!/bin/bash\nprintf "%s\\0" "$PWD" "$@" > "$ARGS"\n'
        'printf "%s" "$PYTEST_XDIST_AUTO_NUM_WORKERS" > "$ROOT_DIR/workers"\n'
    )
    fakes = {"git": FAKE_GIT, "claude": claude}
    for name, body in fakes.items():
        f = bindir / name
        f.write_text(body)
        f.chmod(0o755)
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={
            **os.environ,
            "PYTEST_XDIST_AUTO_NUM_WORKERS": "99",
            "PATH": f"{bindir}:{os.environ['PATH']}",
            "HOME": str(home),
            "LOG": str(tmp_path / "git.txt"),
            "ARGS": str(tmp_path / "args.bin"),
            "ROOT_DIR": str(tmp_path),
            "REPO_ROOT": str(ROOT),
        },
    )
    args = tmp_path / "args.bin"
    return result.returncode, home, args.read_text().split("\0")[:-1] if args.exists() else []


def flag(args, name):
    return args[args.index(name) + 1]


def test_moonlight_builder_runs_in_a_worktree_of_the_moonlight_repo(tmp_path):
    code, home, args = launch(tmp_path, render(tmp_path, 224, repo="Mascotte33/Moonlight"))
    assert code == 0
    assert args[0] == str(home / "mlc-builder-ml224")
    git = (tmp_path / "git.txt").read_text()
    assert f"git clone -q https://github.com/Mascotte33/Moonlight {home}/moonlight" in git
    assert f"{home}/moonlight git worktree add -B claude/issue-224" in git
    assert (home / "mlc-builder-ml224.exit").read_text().strip() == "0"
    assert (home / "mlc-builder-ml224.log").read_text().startswith("START ")
    assert not (home / "mlc-builder-224").exists()
    assert (tmp_path / "cmd.txt.distro").read_text().strip() == "wsl.exe Ubuntu-24.04"


def test_moonlight_builder_keeps_limits_deny_rules_and_agent(tmp_path):
    _, home, args = launch(tmp_path, render(tmp_path, 224, repo="Mascotte33/Moonlight"))
    assert flag(args, "--max-turns") == "60"
    assert flag(args, "--effort") == "medium"
    assert flag(args, "--permission-mode") == "acceptEdits"
    assert flag(args, "--agent") == "builder"
    settings = Path(flag(args, "--settings")).read_text()
    assert settings == (AGENTS / "builder-settings.json").read_text()
    agent = json.loads(Path(flag(args, "--agents")).read_text())["builder"]
    assert "Never skip or weaken a test" in agent["prompt"]
    assert not agent["prompt"].startswith("---")
    assert "model: opus" not in agent["prompt"]
    assert agent["description"]


@pytest.mark.parametrize("repo", ["", "Mascotte33/Moonlight"])
@pytest.mark.parametrize(
    ("labels", "model"),
    [((), "claude-sonnet-5-6"), (("safety-critical",), "claude-opus-5-6")],
)
def test_both_repos_follow_the_same_model_rule(tmp_path, repo, labels, model):
    cmd = render(tmp_path, 5, repo=repo, labels=labels)
    assert f"--model {model} " in cmd
    expected = repo or "{owner}/{repo}"
    assert (tmp_path / "gh.txt").read_text().strip() == f"api repos/{expected}/issues/5"


@pytest.mark.parametrize("round_", [0, 1, 2, 3])
def test_moonlight_prompt_never_reads_as_an_issue_of_this_repo(tmp_path, round_):
    cmd = render(tmp_path, 224, round_, "Mascotte33/Moonlight")
    prompt = re.search(r"claude -p '([^']*)'", cmd).group(1)
    assert prompt.startswith("You are the builder agent")
    assert "issue Moonlight#224" in prompt
    assert not re.search(r"[Ii]ssue #", prompt)
    assert "Start every GitHub comment you post with [mlc:builder]." in prompt
    assert "live_mode stays false" in prompt
    assert '"' not in cmd


def test_this_repo_is_launched_as_before(tmp_path):
    cmd = render(tmp_path, 7)
    assert cmd.startswith(
        "cd ~/moonlight-control && git fetch -q origin main && "
        "(git worktree add -B claude/issue-7 ~/mlc-builder-7 origin/main 2>/dev/null || true) && "
        "git show origin/main:scripts/agents/builder-settings.json > ~/mlc-builder-7.settings.json "
        "&& cd ~/mlc-builder-7 && "
    )
    assert "--agents" not in cmd
    assert "Moonlight#" not in cmd
    assert (
        "claude -p 'You are the builder agent (.claude/agents/builder.md). Implement issue #7 "
        in cmd
    )
    assert render(tmp_path, 7, repo="Mascotte33/Moonlight-Control") == cmd


@pytest.mark.parametrize("round_", [0, 1, 2, 3])
@pytest.mark.parametrize("repo", ["", "Mascotte33/Moonlight"])
def test_every_builder_caps_its_test_workers(tmp_path, repo, round_):
    code, _, _ = launch(tmp_path, render(tmp_path, 7, round_, repo))
    assert code == 0
    assert (tmp_path / "workers").read_text() == "5"


def test_caps_its_test_workers_check_ignores_the_callers_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "5")
    cmd = render(tmp_path, 7).replace("PYTEST_XDIST_AUTO_NUM_WORKERS=5 ", "")
    launch(tmp_path, cmd)
    assert (tmp_path / "workers").read_text() == "99"


def test_failed_moonlight_clone_starts_nothing_and_reports_the_exit(tmp_path):
    cmd = render(tmp_path, 224, repo="Mascotte33/Moonlight")
    code, home, args = launch(tmp_path, cmd, clone_fails=True)
    assert code != 0
    assert args == []
    assert (home / "mlc-builder-ml224.exit").read_text().strip() != "0"


def test_unknown_repo_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="ValidateSet|does not belong"):
        render(tmp_path, 1, repo="someone/else")


def test_running_list_tells_the_two_repos_apart(tmp_path):
    source = (AGENTS / "postman.ps1").read_text()
    command = re.search(r'\$runningCall = & \$wsl "(.*)" \$WslTimeoutSec', source).group(1)
    lines = [
        "11 " + render(tmp_path, 224, repo="Mascotte33/Moonlight"),
        "12 " + render(tmp_path, 224),
    ]
    (tmp_path / "ps.txt").write_text("\n".join(lines) + "\n")
    fake = tmp_path / "pgrep"
    fake.write_text(f"#!/bin/bash\ncat {tmp_path}/ps.txt\n")
    fake.chmod(0o755)
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", command],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.split() == ["224", "ml224"]


@pytest.mark.parametrize("round_", [1, 2, 3])
def test_moonlight_fix_rounds_name_only_evidence_that_repo_has(tmp_path, round_):
    cmd = render(tmp_path, 224, round_, "Mascotte33/Moonlight")
    assert "FUNCTIONAL-TEST" not in cmd
    assert "verdict comment" not in cmd
    assert "uv run pytest" not in cmd
    expected = {
        1: "read the newest review comments and the failed CI log",
        2: "Read every review comment and failed CI log",
        3: "run the tests its .github/workflows/ci.yml runs, force-push with lease",
    }
    assert expected[round_] in cmd


@pytest.mark.parametrize(
    ("round_", "text"),
    [
        (1, "read the newest REVIEW and FUNCTIONAL-TEST verdict comments and the failed CI log"),
        (2, "Read every verdict comment and failed CI log"),
        (
            3,
            "run uv run ruff check . && uv run ruff format --check . "
            "&& uv run pytest -q -n auto --dist worksteal, force-push with lease",
        ),
    ],
)
def test_fix_rounds_of_this_repo_are_unchanged(tmp_path, round_, text):
    assert text in render(tmp_path, 7, round_)
