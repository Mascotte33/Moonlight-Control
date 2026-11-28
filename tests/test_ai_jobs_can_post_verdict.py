import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def test_every_ai_agent_step_may_post_its_verdict_comment():
    steps = []
    for name in ("functional-test.yml", "review.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        for block in text.split("uses: anthropics/claude-code-action")[1:]:
            args = re.search(r"claude_args:(.*?)\n\s+prompt:", block, re.S).group(1)
            steps.append((name, "Bash(gh pr comment *)" in args))
    assert len(steps) == 4
    assert [name for name, allowed in steps if not allowed] == []
