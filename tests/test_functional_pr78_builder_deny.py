import json
from pathlib import Path

import pytest
from test_builder_settings_deny import _denied

SETTINGS = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "builder-settings.json"


def _deny():
    return json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]


def test_settings_parse_and_deny_has_no_duplicates():
    deny = _deny()
    assert len(deny) == len(set(deny))


@pytest.mark.parametrize(
    "rule",
    [
        "Bash(git push * refs/heads/main*)",
        "Bash(git -* push*)",
        "Bash(gh * pr merge*)",
        "Bash(gh * pr review*)",
        "Bash(gh api graphql*PullRequestAutoMerge*)",
        "Bash(gh api graphql*query=@*)",
    ],
)
def test_follow_up_rules_from_61_reached_main(rule):
    assert rule in _deny()


@pytest.mark.parametrize(
    "command",
    [
        "git push upstream refs/heads/main",
        "git push -u origin refs/heads/main",
        "git push origin claude/issue-60:refs/heads/main",
        "git --no-pager push origin main",
        "git --work-tree=/w push origin HEAD:main",
        "gh --repo o/r pr merge 78 --auto --squash",
        "gh -R o/r pr review 78 --approve",
        "gh api graphql -f query=@m.graphql",
        "gh api graphql -F query=@-",
        "gh api graphql -f query='mutation{disablePullRequestAutoMerge(input:{}){id}}'",
    ],
)
def test_other_spellings_of_the_new_paths_are_denied(command):
    assert _denied(command)


@pytest.mark.parametrize(
    "command",
    [
        "git push origin claude/issue-60",
        "git push origin HEAD:refs/heads/claude/issue-60",
        "git push origin refs/heads/claude/issue-60",
        "gh -R o/r pr view 78 --json mergeable",
        "gh --repo o/r pr comment 78 --body-file /tmp/b.md",
        "gh -R o/r pr checks 78",
        "gh api graphql -f query='{viewer{login}}'",
        "git -C /work/wt status",
        "git -C /work/wt diff origin/main",
    ],
)
def test_new_rules_leave_builder_reads_comments_and_own_branch_pushes_allowed(command):
    assert not _denied(command)
