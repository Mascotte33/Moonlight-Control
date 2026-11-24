import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = {"low", "medium"}


def agent_files():
    return sorted((ROOT / ".claude" / "agents").glob("*.md"))


@pytest.mark.parametrize("path", agent_files(), ids=lambda p: p.name)
def test_agent_frontmatter_effort_is_capped(path):
    match = re.search(r"^effort:\s*(\S+)\s*$", path.read_text(), re.M)
    assert match, f"{path.name} has no effort"
    assert match.group(1) in ALLOWED


@pytest.mark.parametrize(
    "path",
    [
        *sorted((ROOT / ".github" / "workflows").glob("*.yml")),
        ROOT / "scripts" / "agents" / "start-builder.ps1",
        ROOT / "scripts" / "agents" / "start-auditor.ps1",
    ],
    ids=lambda p: p.name,
)
def test_cli_effort_flags_are_capped(path):
    for flag in re.findall(r"--effort[=\s]+(\S+)", path.read_text()):
        assert not re.search(r"\b(high|xhigh|max)\b", flag), flag


def test_panel_labels_do_not_advertise_high_effort():
    text = (ROOT / "scripts" / "agents" / "panel.html").read_text()
    assert not re.search(r"\b(high|xhigh)\b", text, re.I)
