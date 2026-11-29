import json
import re
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    "command",
    [
        "git push origin refs/heads/main",
        "git push --force-with-lease origin refs/heads/main",
        "gh -R Mascotte33/Moonlight-Control pr merge 61 --squash",
        "gh --repo Mascotte33/Moonlight-Control pr review 61 --approve",
        "gh api graphql -F query=@merge.graphql",
        "gh api graphql -f query='mutation{enablePullRequestAutoMerge(input:{}){id}}'",
        "git --git-dir=.git push origin main",
        "git -c push.default=current push origin main",
        "git -C /work/wt push origin claude/issue-60",
    ],
)
def test_builder_cannot_reach_main_or_merge_through_global_options_or_bare_refs(command):
    assert _denied(command)
