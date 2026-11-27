import re
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "start-builder.ps1"


def test_every_builder_round_prompt_survives_bash_single_quotes():
    text = SCRIPT.read_text(encoding="utf-8")
    rounds = re.findall(r'^\s*(\d+) \{ "(.*)" \}\s*$', text, re.M)
    assert [r for r, _ in rounds] == ["0", "1", "2", "3"]
    assert [r for r, prompt in rounds if "'" in prompt] == []
    preamble = re.search(r'\$prompt = "(.*)"', text).group(1)
    assert "'" not in preamble
