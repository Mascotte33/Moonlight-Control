import re
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "start-builder.ps1"


def test_every_builder_round_prompt_survives_bash_single_quotes():
    text = SCRIPT.read_text(encoding="utf-8")
    rounds = re.findall(r'^\s*(\d+) \{ "(.*)" \}\s*$', text, re.M)
    assert [r for r, _ in rounds] == ["0", "1", "2", "3"]
    assert [r for r, prompt in rounds if "'" in prompt] == []
    preamble = re.search(r'\$prompt = "(.*)"', text).group(1)
    assert "'" not in preamble


@pytest.mark.parametrize(
    ("script", "role"), [("start-builder", "builder"), ("start-auditor", "auditor")]
)
def test_agent_prompt_marks_its_github_comments(script, role):
    source = SCRIPT.with_name(f"{script}.ps1").read_text()
    prompt = next(line for line in source.splitlines() if line.startswith("$prompt ="))
    assert f"Start every GitHub comment you post with [mlc:{role}]." in prompt
