import json

import pytest
from followup_rest import body_of, created, kind
from test_followup_issue import HEAD, comment, followup

FINDINGS = [
    "`src/mlc/hub/phone/sw.js:37-43`: one page load can mix old and new shell files.",
    "`src/mlc/hub/phone/worker.html:31`: the popover asks to reload too early.",
]
LISTED = f"\n\n1. {FINDINGS[0]}\n   Fix: version the shell.\n2. {FINDINGS[1]}\n   Fix: new text.\n"


@pytest.mark.parametrize(
    "header",
    [
        "**NON-BLOCKING** (all still open)",
        "**NON-BLOCKING (new)**",
        "**NON-BLOCKING (new):**",
        "**NON-BLOCKING:** (all still open)",
        "### NON-BLOCKING (2 items)",
        "NON-BLOCKING (all still open):",
        "**NON-BLOCKING** (2/3 still open)",
        "**NON-BLOCKING** (e.g. from the last round)",
        "**NON-BLOCKING** (all still open).",
        "**NON-BLOCKING (all still open).**",
    ],
)
def test_a_remark_after_the_header_does_not_hide_the_findings(header):
    assert followup.non_blocking_items(header + LISTED) == FINDINGS


def test_the_filed_issue_holds_the_findings_and_their_files(monkeypatch):
    calls = []
    review = (
        f"**NON-BLOCKING** (all still open){LISTED}\nREVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->"
    )

    def fake_gh(*argv):
        calls.append(argv)
        return json.dumps([comment(review)]) if kind(argv) == "comments" else "[]"

    monkeypatch.setattr(followup, "gh", fake_gh)
    followup.main("7", HEAD)
    [issue] = created(calls)
    body = body_of(issue)
    assert all(f"- [ ] Fixed: {finding}" in body for finding in FINDINGS)
    assert "all still open" not in body
    assert "- src/mlc/hub/phone/sw.js" in body.split("## Files")[1]


@pytest.mark.parametrize(
    "line", ["NON-BLOCKING (a.py:1)", "NON-BLOCKING (`Makefile` target is unused)"]
)
def test_a_bracket_that_names_code_is_still_a_finding(line):
    assert followup.non_blocking_items(line) == [line.removeprefix("NON-BLOCKING ")]


def test_a_remark_that_says_none_files_nothing():
    assert followup.non_blocking_items("**NON-BLOCKING** (none)\n\nREVIEW: APPROVE\n") == []


@pytest.mark.parametrize("header", ["**NON-BLOCKING** (none)", "**NON-BLOCKING (none).**"])
def test_a_checks_list_after_a_none_remark_is_not_filed(header):
    assert followup.non_blocking_items(f"{header}\n\n1. Safety: pass\n2. Tests: pass\n") == []


@pytest.mark.parametrize(
    "after",
    [
        "",
        "\n\nREVIEW: APPROVE\n",
        "\nBLOCKING\n- none\n",
        "\n\nChecks\n1. Safety: pass\n",
        "\nNON-BLOCKING:\n- none\n",
    ],
)
def test_a_remark_with_no_list_below_it_is_the_finding(after):
    body = f"**NON-BLOCKING** (estop test is missing){after}"
    assert followup.non_blocking_items(body) == ["(estop test is missing)"]


@pytest.mark.parametrize("after", ["\n- none\n", "\n\nNone.\n"])
def test_a_remark_followed_by_none_files_nothing(after):
    assert followup.non_blocking_items(f"**NON-BLOCKING** (this round){after}") == []


def test_a_remark_without_a_list_keeps_the_findings_around_it():
    body = "NON-BLOCKING: first\nNON-BLOCKING (second)\nNON-BLOCKING: third\n"
    assert followup.non_blocking_items(body) == ["first", "(second)", "third"]


REAL_FIXED = [
    "2. NON-BLOCKING, ports still picked in advance: **fixed**. `dead_url` and `run_wake` hold the"
    " port through `closed_port()` for as long as it is used, and a second guard test covers"
    " `bind((..., 0))`. The allowed files other than `own_port.py` do keep their sockets open.",
    "3. NON-BLOCKING, panel limit test: **fixed**. It now requires `RefreshLimitSeconds` in the"
    " output, so a failed bind on the held port no longer satisfies it.",
    "**NON-BLOCKING**: none. Both findings from the previous review are fixed:\n"
    '- `.claude/agents/builder.md:35-38` now says "Before marking the PR ready".',
]


@pytest.mark.parametrize("text", REAL_FIXED)
def test_a_line_that_only_reports_a_fix_is_not_a_finding(text):
    assert followup.non_blocking_items(text) == []


@pytest.mark.parametrize(
    "item",
    [
        "the race: **fixed**, but the second caller still has it",
        "the race: fixed. The new helper leaks its socket.",
        "too many API calls: **fixed**. This brings a new problem.",
        "the race: not fixed",
        "`a.py:3`: fixed sleep makes the test slow",
        "`a.py:3` leaks. The other one: fixed.",
        "none of the tests covers a hung call",
        "none, but `a.py:3` leaks",
        "None. Both findings are fixed, but `a.py:3` leaks",
    ],
)
def test_a_line_in_doubt_is_still_a_finding(item):
    assert followup.non_blocking_items(f"NON-BLOCKING\n1. {item}\n") == [item]
    assert followup.non_blocking_items(f"**NON-BLOCKING:** {item}") == [item]


@pytest.mark.parametrize(
    "text",
    [
        "**NON-BLOCKING** (none this round)",
        "**NON-BLOCKING** (none this round)\n\nREVIEW: APPROVE\n",
        "NON-BLOCKING: None new.",
        "NON-BLOCKING\n- **None this round.**\n",
        "**NON-BLOCKING:** (none)",
    ],
)
def test_other_ways_to_say_none_file_nothing(text):
    assert followup.non_blocking_items(text) == []


def test_a_list_below_none_this_round_is_kept():
    assert followup.non_blocking_items(f"**NON-BLOCKING** (none this round){LISTED}") == FINDINGS


@pytest.mark.parametrize(
    "item",
    [
        "`src/mlc/agent/estop.py`: fixed. The release is never asserted.",
        "Poll interval: fixed, 5 s sleeps slow the suite",
        "`a.py:3`: fixed",
        ", poll interval: fixed, 5 s sleeps slow the suite",
        ", poll interval: fixed. The caller blocks for a minute.",
        "2 (poll interval): fixed. It now requires a flag. The caller blocks for a minute.",
        "(poll interval): fixed. It now requires a flag the caller doesn\u2019t set.",
        "(release on stop): fixed.",
        "(command socket): fixed.",
        "(the timeout): fixed. `estop.py` now requires a flag.",
    ],
)
def test_a_fix_report_with_anything_unknown_or_safety_related_is_filed(item):
    assert followup.non_blocking_items(f"**NON-BLOCKING** {item}") == [item]
    assert followup.non_blocking_items(f"NON-BLOCKING\n1. {item}\n") == [item]


@pytest.mark.parametrize(
    "text", ["None at this time.", "None. Both earlier findings are resolved.", "No findings."]
)
def test_a_sentence_that_says_none_files_nothing(text):
    assert followup.non_blocking_items(f"NON-BLOCKING: {text}") == []
    assert followup.non_blocking_items(f"NON-BLOCKING\n- {text}\n") == []


def test_no_findings_with_more_text_is_kept():
    text = "No findings are logged when `a.py:3` fails"
    assert followup.non_blocking_items(f"NON-BLOCKING: {text}") == [text]
