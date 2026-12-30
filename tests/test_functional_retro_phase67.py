import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LESSONS = ROOT / "docs" / "lessons.md"
SKILL = ROOT / ".claude" / "skills" / "functional-test" / "SKILL.md"

PWSH = shutil.which("pwsh") or shutil.which("powershell")


def lessons(pr: int) -> list[str]:
    text = LESSONS.read_text(encoding="utf-8").split("```", 2)[-1]
    found = [
        block
        for block in re.split(r"\n(?=## )", text)
        if block.startswith("## ") and re.search(rf"#{pr}\b", block.splitlines()[0])
    ]
    assert found, f"no lesson heading names PR #{pr}"
    return found


def line(block: str, field: str) -> str:
    return next(x for x in block.splitlines() if x.startswith(f"- {field}:"))


def test_lesson_for_pr_310_records_its_blocking_finding() -> None:
    happened = line(lessons(310)[0], "What happened").lower()
    assert "prevention" in happened, "#310's BLOCKING finding was: the lesson applies no prevention"


def test_lesson_cites_the_pr_that_fixed_the_leave_paused_test() -> None:
    block = lessons(470)[0]
    assert "leave-paused" not in block or "#472" in block, "the leave-paused fix is PR #472"


def test_lesson_cites_the_pr_that_changed_the_panel_refresh_limit() -> None:
    block = lessons(445)[0]
    assert "panel refresh" not in block or "#446" in block, "the panel refresh limit is PR #446"


def test_lesson_for_pr_332_does_not_call_the_missed_command_form_covered() -> None:
    happened = line(lessons(332)[0], "What happened")
    assert not re.search(r"covered one spelling \([^)]*string command", happened), (
        "the string-form command was the form the #332 check missed"
    )


def test_lesson_for_pr_334_records_the_resolved_alert_shown_as_firing() -> None:
    assert any("resolv" in block.lower() for block in lessons(334)), (
        "#334 failed twice because a resolved alert was sent as FIRING"
    )


def step(label: str, following: str) -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split(f"\n{label}.")[1].split(f"\n{following}.")[0]


def test_step_5t_requires_a_test_per_state_and_a_matching_word() -> None:
    body = " ".join(step("5t", "5u").split())
    for need in ("one test per state", "paused", "stale and error", "must match", "FAIL"):
        assert need in body, f"step 5t lost {need!r}"


def test_step_5u_requires_the_specific_failure_reason() -> None:
    body = " ".join(step("5u", "6").split())
    for need in ("specific check or reason", "not only a non-zero exit", "FAIL"):
        assert need in body, f"step 5u lost {need!r}"


def test_every_test_function_a_lesson_cites_exists() -> None:
    text = LESSONS.read_text(encoding="utf-8").split("```", 2)[-1]
    cited = re.findall(r"(tests/[\w/]+\.py)::(\w+)((?: and test_\w+)*)", text)
    assert cited, "no lesson cites a test function"
    for path, first, more in cited:
        source = (ROOT / path).read_text(encoding="utf-8")
        for name in [first, *re.findall(r"test_\w+", more)]:
            assert f"def {name}(" in source, f"{path} has no {name}"


@pytest.mark.skipif(PWSH is None or os.name == "nt", reason="needs pwsh and a TZ variable")
def test_step_5f_warning_about_the_datetime_cast_holds_in_the_repeated_hour() -> None:
    script = (
        '$a = "2026-10-25T00:30:00Z"; $b = "2026-10-25T01:10:00Z"; '
        '"$([datetime]$b -gt [datetime]$a) $([datetimeoffset]$b -gt [datetimeoffset]$a)"'
    )
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=os.environ | {"TZ": "Europe/Warsaw"},
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "True"]


def test_task_status_lesson_says_the_branch_match_was_too_strict() -> None:
    body = " ".join(lessons(443))
    assert "too strict and missed suffixed branches" in body, "#443 lesson reverses the finding"
    assert "too loose" not in body


def test_lowercase_hex_lesson_does_not_claim_the_removed_test_still_covers_it() -> None:
    body = " ".join(lessons(230))
    assert "covered it until #419" in body, "#230 lesson claims a removed test still covers it"
    assert "now covers it" not in body
