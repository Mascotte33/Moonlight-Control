import pytest
from workflow_steps import steps

MAIN = "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}"
FALLBACK = "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN_FALLBACK || secrets.CLAUDE_CODE_OAUTH_TOKEN }}"
HAS_EVIDENCE = "hashFiles('.verify-evidence/**') != ''"


def agents(name):
    return [s for s in steps(name) if "claude-code-action" in s.get("uses", "")]


@pytest.mark.parametrize("name", ["review", "functional-test"])
def test_second_attempt_uses_the_fallback_account(name):
    first, retry = agents(name)
    assert first["with"]["claude_code_oauth_token"] == MAIN
    assert first["continue-on-error"] is True
    assert retry["with"]["claude_code_oauth_token"] == FALLBACK
    assert "steps.check.outputs.missing == 'true'" in retry["if"]


def test_tester_without_evidence_gets_a_full_second_attempt():
    retry = agents("functional-test")[1]["with"]
    assert f"--max-turns ${{{{ {HAS_EVIDENCE} && 30 || 80 }}}}" in retry["claude_args"]
    assert HAS_EVIDENCE in retry["prompt"]
    assert "|| 'It left no evidence, so test the whole PR yourself" in retry["prompt"]
