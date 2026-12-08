import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "agents" / "start-builder.ps1"

pwsh = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(pwsh is None, reason="pwsh not installed")

HARNESS = """
param($Issue, $Script, $Round, $Repo)
function gh { '{"labels":[]}' }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle)
    Set-Content -Path $env:CAPTURE -Value $ArgumentList[-1]
}
$extra = @{}
if ($Repo) { $extra.Repo = $Repo }
& $Script -Issue $Issue -Round $Round @extra
"""


def render(tmp_path, issue, round_=0, repo=""):
    harness = tmp_path / "h.ps1"
    harness.write_text(HARNESS)
    capture = tmp_path / "cmd.txt"
    subprocess.run(  # noqa: S603 - fixed args, test harness
        [pwsh, "-NoProfile", "-File", str(harness), str(issue), str(SCRIPT), str(round_), repo],
        env={**os.environ, "CAPTURE": str(capture)},
        check=True,
    )
    return capture.read_text().strip().strip('"')


def run_bash(tmp_path, issue, with_session):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {
        "git": "exit 0",
        "claude": f'echo "CLAUDE $*" >> {tmp_path}/claude.txt',
    }.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    (home / f"mlc-builder-{issue}").mkdir()
    if with_session:
        d = home / ".claude" / "projects" / f"-root-mlc-builder-{issue}"
        d.mkdir(parents=True)
        (d / "s.jsonl").write_text("{}")
    cmd = render(tmp_path, issue)
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=True,
    )
    return (tmp_path / "claude.txt").read_text(), (home / f"mlc-builder-{issue}.log").read_text()


def test_restart_with_existing_session_continues(tmp_path):
    invoked, log = run_bash(tmp_path, 7, True)
    assert "--continue" in invoked
    assert "--continue" in log.splitlines()[0]


def test_first_start_has_no_continue(tmp_path):
    invoked, log = run_bash(tmp_path, 8, False)
    assert "--continue" not in invoked
    assert "--continue" not in log


def test_continue_still_passes_agent_and_safety_flags(tmp_path):
    invoked, _ = run_bash(tmp_path, 9, True)
    flags = ("--agent builder", "--max-turns 60", "--permission-mode acceptEdits", "--settings ")
    for flag in flags:
        assert flag in invoked


def run_failing(tmp_path, issue, git_body, make_worktree):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {
        "git": git_body,
        "claude": f'echo "CLAUDE $*" >> {tmp_path}/claude.txt',
    }.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    if make_worktree:
        (home / f"mlc-builder-{issue}").mkdir()
    cmd = render(tmp_path, issue)
    cmd = cmd.replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=False,
    )
    return result.returncode, (tmp_path / "claude.txt").exists()


def test_failed_fetch_never_starts_claude(tmp_path):
    code, started = run_failing(tmp_path, 10, "exit 1", True)
    assert code != 0
    assert not started


def test_missing_worktree_never_starts_claude(tmp_path):
    code, started = run_failing(tmp_path, 11, "exit 0", False)
    assert code != 0
    assert not started


@pytest.mark.parametrize("claude_code", [0, 3])
def test_exit_file_and_exit_code_carry_the_builder_result(tmp_path, claude_code):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    (home / "mlc-builder-12").mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {"git": "exit 0", "claude": f"exit {claude_code}"}.items():
        f = bindir / name
        f.write_text("#!/bin/bash\n" + body + "\n")
        f.chmod(0o755)
    cmd = render(tmp_path, 12).replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home)},
        check=False,
    )
    assert result.returncode == claude_code
    assert (home / "mlc-builder-12.exit").read_text().strip() == str(claude_code)


def test_failed_setup_still_writes_a_nonzero_exit_file(tmp_path):
    code, started = run_failing(tmp_path, 13, "exit 1", True)
    exit_file = tmp_path / "home" / "mlc-builder-13.exit"
    assert code != 0
    assert not started
    assert exit_file.read_text().strip() not in ("", "0")


PUSHED_AT = 2000
VERDICT = "REVIEW: CHANGES-REQUESTED\nfix the \"quoted\" $(touch pwned) 'finding'"

FAKE_GIT = """#!/bin/bash
case "$*" in
  *"show origin/main:"*) a="$*"; cat "$REPO_ROOT/${a##*origin/main:}";;
  reflog*) cat "$FAKE/reflog";;
  "merge-base origin/main"*) echo base0;;
  "diff --name-only"*) printf 'src/x.py\\0';;
  "diff --no-ext-diff"*) echo "DIFF $3 $4 $6";;
  "rev-parse"*) echo cafe;;
esac
"""

FAKE_GH = """#!/bin/bash
[ -e "$FAKE/gh-down" ] && exit 1
case "$*" in
  *pulls*) echo '[{"number": 321}]';;
  *comments*) cat "$FAKE/comments";;
esac
"""


def comment(body, at, login="claude[bot]"):
    return {"body": body, "created_at": at, "user": {"login": login}}


def stamp(seconds):
    return f"1970-01-01T00:{seconds // 60:02}:{seconds % 60:02}Z"


def fix_round(tmp_path, round_, comments=(), gh_down=False, reflog=None, raw=None, repo=""):
    name = "mlc-builder-ml7" if repo else "mlc-builder-7"
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    (home / name).mkdir()
    (home / "moonlight" / ".git").mkdir(parents=True)
    session = home / ".claude" / "projects" / f"-root-{name}"
    session.mkdir(parents=True)
    (session / "s.jsonl").write_text("{}")
    (home / f"{name}.log").write_text("START 1000\nSTART 1900\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    claude = f'#!/bin/bash\necho "$*" > {tmp_path}/args.txt\ncat > {tmp_path}/stdin.txt\n'
    for tool, body in {"git": FAKE_GIT, "gh": FAKE_GH, "claude": claude}.items():
        f = bindir / tool
        f.write_text(body)
        f.chmod(0o755)
    ref = "refs/remotes/origin/claude/issue-7"
    default = (
        f"ddd444 {ref}@{{2500}} fetch -q origin: fast-forward\n"
        f"bbb222 {ref}@{{{PUSHED_AT}}} update by push\n"
        f"ccc333 {ref}@{{1950}} update by push\n"
        f"aaa111 {ref}@{{1500}} update by push\n"
    )
    (tmp_path / "reflog").write_text(default if reflog is None else reflog)
    (tmp_path / "comments").write_text(json.dumps(list(comments)) if raw is None else raw)
    if gh_down:
        (tmp_path / "gh-down").write_text("")
    cmd = render(tmp_path, 7, round_, repo).replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    assert '"' not in cmd
    subprocess.run(  # noqa: S603 - fixed args, test harness
        ["bash", "-c", cmd],  # noqa: S607 - bash from PATH
        env={
            **os.environ,
            "PATH": f"{bindir}:{os.environ['PATH']}",
            "HOME": str(home),
            "FAKE": str(tmp_path),
            "REPO_ROOT": str(ROOT),
        },
        check=True,
        cwd=tmp_path,
    )
    log = (home / f"{name}.log").read_text()
    return (tmp_path / "args.txt").read_text(), (tmp_path / "stdin.txt").read_text(), log


@pytest.mark.parametrize("round_", [1, 2, 3])
def test_fix_round_starts_a_fresh_session_with_issue_pr_verdicts_and_diff(tmp_path, round_):
    args, stdin, log = fix_round(tmp_path, round_, [comment(VERDICT, stamp(PUSHED_AT + 60))])
    assert "--continue" not in args
    assert "--continue" not in log
    assert "issue #7" in args
    assert "#321" in stdin
    assert VERDICT in stdin
    assert "DIFF aaa111 bbb222 src/x.py" in stdin
    assert "--max-turns 60" in args
    assert "--permission-mode acceptEdits" in args
    assert not list(tmp_path.rglob("pwned"))


def test_fix_round_holds_only_new_verdicts_from_trusted_authors(tmp_path):
    _, stdin, _ = fix_round(
        tmp_path,
        1,
        [
            comment("REVIEW: APPROVE\nOLD-VERDICT", stamp(PUSHED_AT - 60)),
            comment("FUNCTIONAL-TEST: FAIL\nNEW-VERDICT", stamp(PUSHED_AT + 60)),
            comment("REVIEW: APPROVE\nSTRANGER", stamp(PUSHED_AT + 70), "stranger"),
            comment("CHATTER without a verdict line", stamp(PUSHED_AT + 80)),
        ],
    )
    assert "NEW-VERDICT" in stdin
    for text in ("OLD-VERDICT", "STRANGER", "CHATTER"):
        assert text not in stdin


def test_fix_round_without_new_verdict_keeps_the_newest_earlier_ones(tmp_path):
    _, stdin, _ = fix_round(
        tmp_path,
        1,
        [
            comment("REVIEW: APPROVE\nFIRST", stamp(PUSHED_AT - 90)),
            comment("REVIEW: CHANGES-REQUESTED\nSECOND", stamp(PUSHED_AT - 60)),
            comment("FUNCTIONAL-TEST: FAIL\nTESTER", stamp(PUSHED_AT - 50)),
        ],
    )
    assert "SECOND" in stdin
    assert "TESTER" in stdin
    assert "FIRST" not in stdin


def test_fix_round_still_starts_when_github_is_down(tmp_path):
    args, stdin, _ = fix_round(tmp_path, 1, gh_down=True)
    assert "--continue" not in args
    assert "gh pr list" in stdin
    assert "DIFF aaa111 bbb222" in stdin


@pytest.mark.parametrize("raw", ["not json", '[1, {"user": null, "body": 5}]'])
def test_fix_round_survives_malformed_comments(tmp_path, raw):
    _, stdin, _ = fix_round(tmp_path, 1, raw=raw)
    assert "#321" in stdin
    assert "DIFF aaa111 bbb222" in stdin


def test_fix_round_without_a_recorded_push_shows_the_whole_branch(tmp_path):
    _, stdin, _ = fix_round(tmp_path, 1, reflog="")
    assert "DIFF base0 cafe" in stdin


def test_moonlight_fix_round_gets_owner_review_comments_but_not_builder_ones(tmp_path):
    def owner(body):
        row = comment(body, stamp(PUSHED_AT + 60), "Mascotte33")
        return {**row, "author_association": "OWNER"}

    args, stdin, _ = fix_round(
        tmp_path,
        1,
        [owner("LEAD-FINDING"), owner("[mlc:builder] OWN-NOTE")],
        repo="Mascotte33/Moonlight",
    )
    assert "--continue" not in args
    assert "issue Moonlight#7" in args
    assert "LEAD-FINDING" in stdin
    assert "OWN-NOTE" not in stdin
    assert "DIFF aaa111 bbb222" in stdin


def test_fix_round_keeps_valid_verdict_beside_malformed_rows(tmp_path):
    rows = [
        1,
        "text",
        {"user": None, "body": 5},
        {"body": "REVIEW: APPROVE\nBAD-DATE", "user": {"login": "claude[bot]"}, "created_at": "x"},
        comment("REVIEW: CHANGES-REQUESTED\nGOOD-VERDICT", stamp(PUSHED_AT + 60)),
    ]
    _, stdin, _ = fix_round(tmp_path, 1, rows)
    assert "GOOD-VERDICT" in stdin
    assert "DIFF aaa111 bbb222" in stdin


def test_fix_round_still_starts_when_git_fails(tmp_path, monkeypatch):
    failing = FAKE_GIT.replace(
        '  *"show origin/main:"*)',
        '  "fetch -q origin claude"*|reflog*|merge-base*|diff*|rev-parse*) exit 1;;\n'
        '  *"show origin/main:"*)',
    )
    monkeypatch.setattr(f"{__name__}.FAKE_GIT", failing)
    args, stdin, _ = fix_round(tmp_path, 1, [comment(VERDICT, stamp(PUSHED_AT + 60))])
    assert "--continue" not in args
    assert "#321" in stdin
    assert "Unavailable" in stdin
