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


@pytest.mark.parametrize(
    "item",
    [
        "2 (poll interval): fixed. It now requires a flag, and the caller blocks for a minute.",
        "(lock): fixed. It now covers the writer, which needed a second lock.",
        "(cleanup): fixed. It now covers close(), the socket stays open.",
        "2 (default host): fixed. `HOST` now says `0.0.0.0`.",
        "2 (retry wait): fixed. The code waits 10 s.",
        "2 (retry wait): fixed. See `a.py:3`. The code waits 10 s.",
        "2 (retry wait): fixed. See `a.py:3`, it waits 10 s.",
        "2 (retry wait): fixed. See `src/mlc/agent/estop.py:3`.",
        "2 (retry wait): fixed, with a test that sleeps 10 s.",
        "2 (retry wait) in one caller: fixed.",
        "2 (retry wait), 3 (docs) open, 4 (names): fixed.",
        ", the handle leaks and docs: fixed.",
        ", panel limit test: **fixed**. It now requires `RefreshLimitSeconds` in the output, so a"
        " failed bind on the held port no longer satisfies it. The port stays open.",
    ],
)
def test_text_that_is_not_a_known_whole_report_is_filed(item):
    assert followup.non_blocking_items(f"**NON-BLOCKING** {item}") == [item]
    assert followup.non_blocking_items(f"NON-BLOCKING\n1. {item}\n") == [item]


@pytest.mark.parametrize(
    "item",
    [
        "3 (source-grep tests): fixed.**",
        "1 (untrusted verdicts): fixed, with a test.",
        "(never dispatch a `needs-human` issue): fixed. `lead.md:42` says so.",
        "5 (`os.pathsep`, missing `timeout`): fixed.**"
        " See `tests/test_panel_board_functional.py:67` and `:97`.",
    ],
)
def test_a_real_report_with_nothing_but_a_pointer_is_left_out(item):
    assert followup.non_blocking_items(f"**NON-BLOCKING {item}\n\nREVIEW: APPROVE\n") == []


@pytest.mark.parametrize(
    "body",
    [
        "NON-BLOCKING\n1. 2 (lock): fixed.\n   The writer has no lock.\n2. next\n",
        "NON-BLOCKING\n1. 2 (lock): fixed.\n\n   The writer has no lock.\n2. next\n",
        "NON-BLOCKING\n1. 2 (lock): fixed.\nThe writer has no lock.\n2. next\n",
        "NON-BLOCKING 2 (lock): fixed.\nThe writer has no lock.\nNON-BLOCKING: next\n",
        "NON-BLOCKING 2 (lock): fixed.\n  - The writer has no lock.\nNON-BLOCKING: next\n",
        "NON-BLOCKING 2 (lock): fixed.\n- The writer has no lock.\nNON-BLOCKING: next\n",
        "NON-BLOCKING 2 (lock): fixed.\n\n- The writer has no lock.\nNON-BLOCKING: next\n",
        "NON-BLOCKING 2 (lock): fixed.\n\nThe writer has no lock.\nNON-BLOCKING: next\n",
    ],
)
def test_text_below_a_fix_report_is_filed_with_it(body):
    first, second = followup.whole_findings(body)
    lines = first.split("\n")
    assert lines[0] == "2 (lock): fixed."
    assert lines[-1].strip(" -") == "The writer has no lock."
    assert second == "next"


def test_none_with_an_open_finding_beside_a_fixed_one_is_filed():
    text = "None. Both findings stay open, the docs finding is fixed"
    assert followup.non_blocking_items(f"NON-BLOCKING: {text}") == [text]


def test_another_section_below_a_fix_report_does_not_file_it():
    body = "NON-BLOCKING 2 (lock): fixed.\n\n**Checked**\n- Safety: pass\n\nREVIEW: APPROVE\n"
    assert followup.non_blocking_items(body) == []


@pytest.mark.parametrize(
    "item",
    [
        "`src/mlc/agent/estop.py:4`: **fixed**. The SIGTERM path never sends `X`.",
        "`src/mlc/agent/estop.py:4` release on stop: resolved. SIGTERM is untested.",
        "`firmware/x.ino:9` timeout: fixed. The estop path fails when the port is lost.",
        "`scripts/a.py:3`: fixed. `scripts/b.py:9` cannot handle an empty list.",
        "`scripts/a.py:3`: fixed. The test doesn't cover the timeout.",
        "1 (poll interval): still open, 2 (docs): fixed.",
        "1 (poll interval): not fixed; 2 (docs): fixed.",
        ", `scripts/a.py:3` still leaks the handle; `scripts/b.py:9`: fixed.",
        "2 (retry wait): fixed. The docstring now says 5 s, the code waits 10 s.",
        "2 (error text): fixed. The error now includes the token.",
        "2 (default host): fixed. The template now says bind to every address.",
    ],
)
def test_the_open_remarks_the_tester_found_beside_a_fixed_report_are_filed(item):
    assert followup.whole_findings(f"NON-BLOCKING\n1. {item}\n") == [item]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (LISTED, [f"{FINDINGS[0]}\n  Fix: version the shell.", f"{FINDINGS[1]}\n  Fix: new text."]),
        ("\n1. a\n   - b\n     - c\n\n   d\n2. e\n", ["a\n  - b\n    - c\n  d", "e"]),
        ("\n1. a\nb\n2. c\n", ["a\n  b", "c"]),
        ("\n  1. a\n     b\n", ["a\n  b"]),
        (": a\n- b\n1. c\n\nREVIEW: APPROVE\n", ["a\n  - b\n  1. c"]),
        (": a\n\n**Checked**\n- Safety: pass\n", ["a"]),
        ("\n1. a\n\nNo test was removed.\n", ["a"]),
        ("\n1. a\n<!-- reviewed-sha: x -->\n   b\n", ["a"]),
        ("\n1. a\n\nBLOCKING\n1. c\n   d\n", ["a"]),
    ],
)
def test_a_finding_keeps_the_lines_below_it(body, expected):
    assert followup.whole_findings(f"NON-BLOCKING{body}") == expected


def test_items_of_one_list_stay_separate_findings():
    body = "1. **NON-BLOCKING** a\n   Fix: b\n2. **NON-BLOCKING** c\n3. Safety: pass\n"
    assert followup.whole_findings(body) == ["a\n  Fix: b", "c"]


def test_indented_text_below_none_is_filed():
    body = "NON-BLOCKING\n- none\n  The keys stay held after estop.\n"
    assert followup.whole_findings(body) == ["none\n  The keys stay held after estop."]


def test_a_real_checks_list_below_none_files_nothing():
    body = (
        "**NON-BLOCKING:** none.\n\n1. **Safety:** only CI scripts, their tests and the feature map"
        " change. No input path, stop/pause/estop path, `live_mode` or network binding is touched."
    )
    assert followup.whole_findings(body) == []


@pytest.mark.parametrize(
    "line",
    [
        "blocking after estop, so keys stay held.",
        "# release every key",
        "Blocking calls keep the keys held.",
        "non-blocking",
        "non-blocking mode keeps the keys held.",
        "BLOCKING is what the log says.",
    ],
)
@pytest.mark.parametrize("pad", ["   ", "\t"])
def test_an_indented_line_never_cuts_off_an_inline_finding(line, pad):
    body = f"**NON-BLOCKING** the worker hangs.\n{pad}{line}\n{pad}Fix: add a timeout.\n"
    assert followup.whole_findings(f"{body}\n**BLOCKING**\n1. other\n") == [
        f"the worker hangs.\n  {line}\n  Fix: add a timeout."
    ]


def test_a_wrapped_line_starting_with_blocking_stays_with_its_finding():
    body = "NON-BLOCKING: the loop keeps\nblocking after estop.\nBLOCKING\n1. other\n"
    assert followup.whole_findings(body) == ["the loop keeps\n  blocking after estop."]


def test_indented_inline_findings_stay_separate():
    body = "  1. **NON-BLOCKING** a\n     Fix: b\n  2. **NON-BLOCKING** c\n"
    assert followup.whole_findings(body) == ["a\n  Fix: b", "c"]


@pytest.mark.parametrize(
    "remark",
    [
        "**Still open:** estop never releases the held keys.",
        "**Still open:** the writer has no lock.",
        "**Still open**",
        "Still broken",
        "**Tests:** the writer is never tested.",
        "**Safety:** estop never releases the held keys.",
        "**Still open:**\n- the writer has no lock.",
        "**Still open:**\n\n- the writer has no lock.",
    ],
)
@pytest.mark.parametrize("start", ["NON-BLOCKING", "- NON-BLOCKING", "NON-BLOCKING\n1."])
def test_an_open_remark_below_a_fix_report_is_filed_with_it(remark, start):
    [finding] = followup.whole_findings(f"{start} 2 (lock): fixed.\n\n{remark}\n")
    lines = [line.strip() for line in finding.split("\n")]
    assert lines == ["2 (lock): fixed.", *remark.replace("\n\n", "\n").split("\n")]


@pytest.mark.parametrize(
    "heading",
    ["**Checked, no finding**", "**Safety: pass.**", "**Tests:**", "Checks:", "**Code rules**"],
)
def test_a_known_closing_heading_below_a_fix_report_does_not_file_it(heading):
    body = f"NON-BLOCKING 2 (lock): fixed.\n\n{heading}\n- no `src/` change\n\nREVIEW: APPROVE\n"
    assert followup.whole_findings(body) == []
