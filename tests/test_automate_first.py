import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAUDE_MD = (ROOT / "CLAUDE.md").read_text()
LEAD = (ROOT / ".claude" / "agents" / "lead.md").read_text()
LABELS = (ROOT / ".github" / "workflows" / "labels.yml").read_text()


def test_claude_md_states_automate_first_rule():
    assert "Automate first" in CLAUDE_MD
    assert "repeats.json" in CLAUDE_MD
    assert "`automate` issue" in CLAUDE_MD


def test_claude_md_stays_within_line_limit():
    assert len(CLAUDE_MD.splitlines()) <= 80


def test_lead_counts_repeats_and_opens_issue_at_three():
    assert "repeats.json" in LEAD
    assert "agent-data" in LEAD
    assert "reaches 3" in LEAD
    assert "`automate` issue" in LEAD


def test_lead_steps_are_numbered_consecutively():
    steps = [int(n) for n in re.findall(r"^(\d+)\. ", LEAD, re.M)]
    assert steps == list(range(1, len(steps) + 1))


def test_automate_label_is_created():
    assert re.search(r"gh label create automate\b", LABELS)


def test_every_label_the_lead_uses_is_created():
    for label in ["agent-ready", "safety-critical", "needs-human", "automate"]:
        assert f"gh label create {label} " in LABELS

