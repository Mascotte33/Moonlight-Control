import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEAD = (ROOT / ".claude" / "agents" / "lead.md").read_text()


def test_no_laptop_agent_or_label_remains():
    assert not (ROOT / ".claude" / "agents" / "laptop-operator.md").exists()
    assert (ROOT / ".claude" / "agents" / "machine-operator.md").exists()
    sources = [ROOT / "CLAUDE.md", ROOT / "README.md"]
    sources.append(ROOT / ".github" / "workflows" / "labels.yml")
    sources += list((ROOT / ".claude").rglob("*.md"))
    for path in sources:
        assert not re.search(r"\blaptops?\b", path.read_text(), re.I), path


def test_lead_repeat_threshold_is_three_in_both_documents():
    assert "at 3" in (ROOT / "CLAUDE.md").read_text()
    assert "reaches 3" in LEAD


def test_lead_skips_machine_issues_for_builders():
    assert "without `machine`" in LEAD


def test_machine_operator_never_enables_live_mode():
    text = (ROOT / ".claude" / "agents" / "machine-operator.md").read_text()
    assert "Never turn on live mode" in text
