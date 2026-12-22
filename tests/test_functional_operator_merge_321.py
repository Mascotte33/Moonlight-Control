import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def flat(path):
    return " ".join((ROOT / path).read_text().split())


def test_operator_merge_script_exists_and_matches_lead_rule():
    operator = flat(".claude/agents/machine-operator.md")
    lead = flat(".claude/agents/lead.md")
    command = "powershell -File scripts/ci/merge-pr.ps1 -Pr <n>"
    assert command in operator and command in lead
    assert (ROOT / "scripts/ci/merge-pr.ps1").is_file()


def test_operator_has_no_other_merge_path():
    operator = flat(".claude/agents/machine-operator.md")
    assert not re.search(r"gh pr merge|--auto|--admin", operator)


def test_operator_issue_labels_and_other_sections_kept():
    operator = flat(".claude/agents/machine-operator.md")
    assert "`safety-critical` when it applies" in operator
    assert "Never turn on live mode" in operator
    assert "operator | ref | DONE/FAILED/QUESTION" in operator
