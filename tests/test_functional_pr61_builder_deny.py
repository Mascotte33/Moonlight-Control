import json
import re
from pathlib import Path

import pytest

SETTINGS = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "builder-settings.json"


def _denied(command):
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in deny:
        m = re.fullmatch(r"Bash\((.*)\)", rule)
        if m and re.fullmatch(".*".join(map(re.escape, m.group(1).split("*"))), command):
            return True
    return False


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 61 --squash",
        "git push --force origin claude/issue-61",
        "git push origin main",
        "git push origin HEAD:main",
        "git push --force-with-lease origin main",
    ],
)
def test_the_listed_rules_block_their_obvious_form(command):
    assert _denied(command)


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X PUT repos/Mascotte33/Moonlight-Control/pulls/61/merge",
        "gh api -X POST repos/Mascotte33/Moonlight-Control/pulls/61/reviews -f event=APPROVE",
        "git push origin +HEAD:main",
        "git push --force-with-lease origin HEAD:main",
        "git push origin HEAD --force",
    ],
    ids=["api-merge", "api-self-approve", "plus-refspec-main", "lease-to-main", "trailing-force"],
)
def test_builder_cannot_merge_approve_or_push_main_by_another_spelling(command):
    assert _denied(command)


@pytest.mark.parametrize(
    "command",
    [
        "git push origin HEAD:refs/heads/main",
        "git push origin refs/heads/claude/issue-60:refs/heads/main",
        "gh api graphql -f query='mutation{mergePullRequest(input:{pullRequestId:\"X\"}){id}}'",
        "gh api graphql -f query='mutation{addPullRequestReview(input:{event:APPROVE}){id}}'",
        "git -C . push origin main",
        "git push --mirror origin",
        "git push --all origin",
    ],
    ids=[
        "full-ref-main",
        "full-ref-to-full-ref-main",
        "graphql-merge",
        "graphql-self-approve",
        "git-C-push-main",
        "mirror",
        "all-branches",
    ],
)
def test_builder_cannot_reach_main_or_merge_by_full_ref_graphql_or_git_options(command):
    assert _denied(command)


def test_own_branch_lease_push_after_the_refspec_stays_allowed():
    assert not _denied("git push origin claude/issue-60 --force-with-lease")


@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin claude/issue-60",
        "git push origin HEAD:refs/heads/claude/issue-60",
        "git push --force-with-lease origin HEAD:claude/issue-60",
        "git push origin claude/issue-60 --follow-tags",
        "git -C /work/wt status",
        "git -C /work/wt log --oneline",
        'gh api graphql -f query=\'{repository(owner:"o",name:"r"){id}}\'',
    ],
)
def test_round_4_rules_leave_own_branch_pushes_git_c_reads_and_graphql_queries_allowed(command):
    assert not _denied(command)
