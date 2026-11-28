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
