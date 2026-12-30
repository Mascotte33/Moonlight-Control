import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import report_charts  # noqa: E402 - sibling script, not a package
import report_data  # noqa: E402 - sibling script, not a package
import report_process  # noqa: E402 - sibling script, not a package


def step(number):
    text = (ROOT / ".claude" / "agents" / "builder.md").read_text(encoding="utf-8")
    found = re.search(rf"^{number}\. (.*?)(?=^\d+\. |\Z)", text, re.M | re.S)
    assert found, f"builder.md lost step {number}"
    return " ".join(found.group(1).split())


def test_input_proof_rules_sit_in_the_step_before_ready():
    text = step(5)
    for rule in (
        "Before marking the PR ready also",
        "at least one real sample",
        "prove a workflow change on its real trigger",
        "if that trigger runs only from main",
        "note in the PR that the real trigger is unproven until merge",
        "wrong types, missing keys, timeouts and error answers",
    ):
        assert rule in text
    assert "Before the first push" not in text
    assert step(6).startswith("Mark the PR ready")


def test_rebase_rule_keeps_conflicts_with_the_builder():
    text = step(7)
    assert "After a FAIL or CHANGES-REQUESTED never push a rebase without the fix" in text
    assert "--force-with-lease" in text
    assert "Never label a PR `needs-human` for a conflict" in text


def test_process_log_row_is_read_by_the_report_and_marked_on_the_chart():
    plan = (ROOT / "docs" / "plan.md").read_text(encoding="utf-8")
    rows = [c for c in report_process.parse_changes(plan) if c["change"].startswith("#493 ")]
    assert len(rows) == 1
    assert rows[0]["phase"] == "7"
    assert rows[0]["metric"] == "functional FAILs"
    days = report_data.by_day(
        [{"pr": 493, "merged_at": f"{rows[0]['date']}T12:00:00Z", "phase": 7}]
    )
    assert report_charts.quality_chart(days, rows).count('class="change"') == 1
