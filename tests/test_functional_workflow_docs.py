import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_builder_requires_brief_and_self_review_before_ready():
    text = (ROOT / ".claude" / "agents" / "builder.md").read_text()
    assert "## Brief" in text and "- [ ] Brief" in text
    assert "- [ ] Self-review" in text and "## Self-review" in text
    assert text.index("Self-review before ready") < text.index("Mark the PR ready")


def test_builder_steps_are_numbered_consecutively():
    text = (ROOT / ".claude" / "agents" / "builder.md").read_text()
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", text, re.M)]
    assert numbers == list(range(1, len(numbers) + 1))


def test_workflow_doc_references_existing_tests_and_scripts():
    text = (ROOT / "docs" / "workflow.md").read_text()
    tests = re.findall(r"`(test_\w+\.py)`", text)
    scripts = re.findall(r"`(\w+\.ps1)`", text)
    assert tests
    assert scripts
    for name in tests:
        assert (ROOT / "tests" / name).exists(), name
    for name in scripts:
        assert list((ROOT / "scripts").rglob(name)), name


def test_builder_proves_real_inputs_and_fixes_before_a_rebase_push():
    text = " ".join((ROOT / ".claude" / "agents" / "builder.md").read_text().split())
    for rule in (
        "test a parser or collector with at least one real sample",
        "Before marking the PR ready also",
        "prove a workflow change on its real trigger",
        "if that trigger runs only from main",
        "wrong types, missing keys, timeouts and error answers",
        "After a FAIL or CHANGES-REQUESTED never push a rebase without the fix",
    ):
        assert rule in text
