import json
import re
from pathlib import Path

SETTINGS = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "builder-settings.json"


def test_builder_can_never_merge_approve_force_push_or_write_agent_config():
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in (
        "Bash(gh pr merge *)",
        "Bash(gh pr review *)",
        "Bash(gh secret *)",
        "Bash(git push --force *)",
        "Bash(git push -f *)",
        "Bash(git push origin main*)",
        "Bash(sudo *)",
        "Bash(wsl *)",
        "Edit(.claude/**)",
        "Write(.claude/**)",
    ):
        assert rule in deny


def _denied(command):
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in deny:
        m = re.fullmatch(r"Bash\((.*)\)", rule)
        if m and re.fullmatch(".*".join(map(re.escape, m.group(1).split("*"))), command):
            return True
    return False


def test_builder_keeps_its_own_branch_pushes_and_reads():
    for command in (
        "git push",
        "git push -q -u origin claude/issue-60",
        "git push --force-with-lease",
        "git push --force-with-lease origin claude/issue-60",
        "git push origin HEAD --force-with-lease",
        "gh pr view 61 --json mergeable",
        "gh pr comment 61 --body-file /tmp/b.md",
        "gh api repos/o/r/issues/61/comments --jq .[].body",
        "gh api repos/o/r/actions/runs/1/jobs",
    ):
        assert not _denied(command), command
