from pathlib import Path

OPERATOR = Path(__file__).resolve().parents[1] / ".claude/agents/machine-operator.md"


def text():
    return " ".join(OPERATOR.read_text().split())


def test_code_bugs_become_agent_ready_issues_for_a_builder():
    body = text()
    assert "A code bug found on a machine becomes a new issue (`agent-ready`" in body
    assert "a builder fixes it, never you" in body


def test_operator_prs_are_inventory_or_vault_only_and_always_close_an_issue():
    body = text()
    assert "Open PRs only for inventory or vault data, always with `Closes #<n>`" in body
    assert "Report results as a PR" not in body


def test_operator_never_merges_and_merges_go_through_the_gated_script():
    body = text()
    assert (
        "Never merge: merges go only through `powershell -File scripts/ci/merge-pr.ps1 -Pr <n>`"
        in body
    )
    assert "gh pr merge" not in body
