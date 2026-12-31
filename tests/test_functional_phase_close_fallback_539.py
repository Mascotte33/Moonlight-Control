import os
import subprocess

import pytest
from test_phase_close import close_with_pr, git, lines, merged

pytestmark = pytest.mark.skipif(os.name == "nt", reason="fake gh needs a shebang")


@pytest.mark.parametrize("comment_fails", [False, True])
def test_fallback_body_is_the_kept_branch_note_then_the_whole_checklist(tmp_path, comment_fails):
    (tmp_path / "no-prs").touch()
    if comment_fails:
        (tmp_path / "no-comments").touch()
    rows = [{**merged(40, "2026-12-13"), "needs_retro": True}]
    with pytest.raises(subprocess.CalledProcessError) as failed:
        close_with_pr(tmp_path, rows=rows)
    assert failed.value.returncode == 1
    [edit] = lines(tmp_path / "edited.jsonl")
    note, checklist = edit[-1].split("Phase 5 has no open issue or PR left. Close it out.")
    assert note.startswith("`gh pr create` failed")
    assert "Branch `claude/issue-902` is pushed" in note
    assert "do not regenerate or overwrite it" in note
    assert "gh pr create --repo" in note
    assert "docs/lessons.md: #40." in checklist
    assert checklist.count("## Acceptance criteria") == 1
    assert checklist.count("## Files") == 1
    assert "- tests/test_phase_metrics.py" in checklist
    comments = lines(tmp_path / "comments.jsonl")
    assert [c[-1] + "\n" for c in comments] == ([] if comment_fails else [note])
    origin = str(tmp_path / "origin.git")
    kept = git(tmp_path, "--git-dir", origin, "branch", "--list", "claude/*")
    assert kept.split() == ["claude/issue-902"]


@pytest.mark.parametrize(
    ("tokens", "shown"),
    [
        (
            {"GH_TOKEN": "ghs_firstfirst", "GITHUB_TOKEN": "ghs_secondsecond"},
            ["GH_TOKEN=***", "GITHUB_TOKEN=***"],
        ),
        ({"GH_TOKEN": "", "GITHUB_TOKEN": "ghs_secondsecond"}, ["GITHUB_TOKEN=***"]),
    ],
)
def test_every_set_token_is_redacted_and_an_empty_one_leaves_the_text_alone(
    tmp_path, capfd, monkeypatch, tokens, shown
):
    for name, value in tokens.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "no-prs").touch()
    (tmp_path / "no-comments").touch()
    with pytest.raises(subprocess.CalledProcessError):
        close_with_pr(tmp_path)
    log = "".join(capfd.readouterr())
    for command in ("pr create", "issue comment"):
        assert f"gh {command} failed: GraphQL: not permitted to create pull requests" in log
    for text in shown:
        assert log.count(text) == 2
    for value in filter(None, tokens.values()):
        assert value not in log
