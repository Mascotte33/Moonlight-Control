"""Functional coverage for PR #1: self-improvement loop (lessons, metrics, retro, self-audit).

These are docs/skills, so the tests check that the loop is wired together and cannot
silently erode the hard rules: files exist, skills are loadable, every path they
reference exists, and CLAUDE.md still carries every hard rule.
"""

import re
from pathlib import Path

import pytest
from workflow_steps import steps

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".claude" / "skills"
CLAUDE_MD = ROOT / "CLAUDE.md"
LESSONS = ROOT / "docs" / "lessons.md"
METRICS = ROOT / "docs" / "agent-metrics.md"

NEW_SKILLS = ["retro", "self-audit"]

HARD_RULES = [
    "The agent and dashboard NEVER send game input",
    "Every stop, pause or estop path must release all inputs",
    "`live_mode` is false in every automated run",
    "Network services bind to 127.0.0.1 or the Tailscale IP only. Never 0.0.0.0.",
    "No secrets in the repo",
    "Never skip, disable or weaken a test to get CI green",
    "Contract changes (contract/) need a schema_version bump and the `safety-critical` label",
]


def _frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "skill must start with a --- frontmatter block"
    out = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def _skill_text(name: str) -> str:
    path = SKILLS / name / "SKILL.md"
    assert path.is_file(), f"missing skill {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


# --- Files exist ---------------------------------------------------------------


@pytest.mark.parametrize("path", [LESSONS, METRICS, CLAUDE_MD])
def test_loop_files_exist(path: Path) -> None:
    assert path.is_file()


@pytest.mark.parametrize("name", NEW_SKILLS)
def test_skill_frontmatter_valid(name: str) -> None:
    fm = _frontmatter(_skill_text(name))
    assert fm.get("name") == name, "frontmatter name must match directory"
    assert len(fm.get("description", "")) > 20


# --- Safety: the loop can never weaken tests / hard rules ----------------------


@pytest.mark.parametrize("name", NEW_SKILLS)
def test_skill_forbids_weakening_safety(name: str) -> None:
    text = _skill_text(name).lower()
    assert "never weaken" in text
    for word in ("test", "hard rule", "safety"):
        assert word in text


def test_claude_md_forbids_weakening_and_keeps_hard_rules() -> None:
    text = CLAUDE_MD.read_text(encoding="utf-8")
    assert "may never weaken a test, a hard rule or a safety check" in text
    for rule in HARD_RULES:
        assert rule in text, f"hard rule missing from CLAUDE.md: {rule}"


def test_claude_md_stays_short() -> None:
    assert len(CLAUDE_MD.read_text(encoding="utf-8").splitlines()) <= 80


GATE_ITEMS = [
    "Gates, each passing before the next",
    "pre-production (unit, functional, integration, API, regression, config, input validation, "
    "error handling, security, authorization tests)",
    "deployment (build, migrations, env vars, health, smoke, dependencies)",
    "release (canary machine first, feature flags, error/API monitoring, rollback)",
    "post-release (logs, exceptions, performance, uptime, usage, DB monitoring, "
    "backup verification)",
]


def test_claude_md_keeps_every_testing_gate() -> None:
    text = " ".join(CLAUDE_MD.read_text(encoding="utf-8").split())
    for item in GATE_ITEMS:
        assert item in text, f"testing gate missing from CLAUDE.md: {item}"


# --- Wiring: CLAUDE.md -> lessons / skills; skills -> files -------------------


def test_claude_md_wires_the_loop() -> None:
    text = CLAUDE_MD.read_text(encoding="utf-8")
    assert "docs/lessons.md" in text
    for name in NEW_SKILLS:
        assert f"`{name}`" in text, f"CLAUDE.md does not mention the {name} skill"
    assert "`self-improvement`" in text


@pytest.mark.parametrize("name", NEW_SKILLS + ["functional-test", "run-fake-stack"])
def test_skill_referenced_paths_exist(name: str) -> None:
    text = _skill_text(name)
    refs = set(re.findall(r"\b((?:docs|contract|src|tests|\.github)/[\w./-]+\.\w+)", text))
    refs |= {"CLAUDE.md"} if "CLAUDE.md" in text else set()
    for ref in refs:
        assert (ROOT / ref).exists(), f"{name} references missing file {ref}"


def test_skills_mentioned_anywhere_exist() -> None:
    corpus = CLAUDE_MD.read_text(encoding="utf-8") + "".join(
        p.read_text(encoding="utf-8") for p in SKILLS.glob("*/SKILL.md")
    )
    for name in re.findall(r"skill(?:: |\s+)`([a-z][a-z-]+)`\)", corpus):
        assert (SKILLS / name / "SKILL.md").is_file(), f"unknown skill {name}"
    for name in re.findall(r"`([a-z-]+)` skill", corpus):
        assert (SKILLS / name / "SKILL.md").is_file(), f"unknown skill {name}"


# --- Retro: prevention order and outputs ---------------------------------------


def test_retro_prefers_tests_over_rules() -> None:
    text = _skill_text("retro")
    t, s, c = text.find("a test"), text.find("a step in a skill"), text.find("a rule in CLAUDE.md")
    assert -1 < t < s < c, "retro must prefer test > skill step > CLAUDE.md rule"


def test_retro_writes_to_both_docs() -> None:
    text = _skill_text("retro")
    assert "docs/agent-metrics.md" in text
    assert "docs/lessons.md" in text
    assert "repeat" in text.lower()


# --- Lessons format ------------------------------------------------------------


def test_lessons_format_block() -> None:
    text = LESSONS.read_text(encoding="utf-8")
    assert "Newest first" in text
    for field in ("What happened:", "Root cause:", "Prevention:"):
        assert field in text
    assert re.search(r"## YYYY-MM-DD — .+\(PR #n\)", text)


def test_recorded_lessons_follow_format() -> None:
    text = LESSONS.read_text(encoding="utf-8").split("```", 2)[-1]  # skip the format example
    for block in re.split(r"\n(?=## )", text):
        if not block.startswith("## "):
            continue
        assert re.match(r"## \d{4}-\d{2}-\d{2} — .+\(PRs? #\d+(, #\d+)*\)", block), block
        for field in ("What happened:", "Root cause:", "Prevention:"):
            assert field in block, f"lesson missing {field}: {block[:60]}"


def test_recorded_lessons_name_a_check() -> None:
    text = LESSONS.read_text(encoding="utf-8").split("```", 2)[-1]
    for block in re.split(r"\n(?=## )", text):
        if not block.startswith("## "):
            continue
        prevention = next(line for line in block.splitlines() if line.startswith("- Prevention:"))
        named = (
            r"\btests/[\w/]+\.py\b|\bstep \d[a-z]?\b"
            r"|\brule (?:added|proposed)\b|open for the auditor"
        )
        assert re.search(named, prevention, re.I), block[:60]
        for path in re.findall(r"\btests/[\w/]+\.py\b", prevention):
            assert (ROOT / path).is_file(), f"{path} does not exist: {block[:60]}"


# --- Metrics -------------------------------------------------------------------


def _tables(text: str) -> list[list[list[str]]]:
    tables, cur = [], []
    for line in text.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(set(c) <= {"-", " ", ":"} for c in cells):
                cur.append(cells)
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    return tables


def test_metrics_table_has_targets() -> None:
    header, *rows = _tables(METRICS.read_text(encoding="utf-8"))[0]
    assert header == ["Metric", "How it is counted", "Target"]
    names = {r[0] for r in rows}
    for expected in (
        "First-pass CI",
        "Review findings",
        "Functional-test failures",
        "Fix rounds",
        "Escaped bugs",
        "Repeat mistakes",
        "Agent runs per PR",
    ):
        assert expected in names
    for r in rows:
        assert re.search(r"\d", r[2]), f"metric {r[0]} has no numeric target"


def test_metrics_rows_are_collected_by_script() -> None:
    text = METRICS.read_text(encoding="utf-8")
    assert "metrics.jsonl" in text
    assert "agent-data" in text
    assert (ROOT / "scripts" / "ci" / "pr-metrics.py").is_file()


def test_verdict_strings_consistent() -> None:
    # metrics counts "FUNCTIONAL-TEST: FAIL"; the functional-test skill must emit exactly that.
    assert "FUNCTIONAL-TEST: FAIL" in METRICS.read_text(encoding="utf-8")
    assert "FUNCTIONAL-TEST: FAIL" in _skill_text("functional-test")


def test_functional_skill_runs_timestamp_tests_under_utc() -> None:
    text = _skill_text("functional-test")
    assert "5f." in text
    assert "TZ=UTC" in text and "TZ=Europe/Warsaw" in text


def test_functional_skill_covers_offset_timestamps_and_stuck_recovery() -> None:
    text = _skill_text("functional-test")
    step_5f = text.split("\n5f.")[1].split("\n5g.")[0]
    assert "+01:00" in step_5f and "string compare" in step_5f
    step_5k = text.split("\n5k.")[1].split("\n5j.")[0]
    for need in ("hung readers stuck", "never release", "FAIL"):
        assert need in step_5k


def test_every_signal_handler_has_a_sigterm_test() -> None:
    sources = list((ROOT / "src").rglob("*.py"))
    handlers = [p for p in sources if "signal.signal(" in p.read_text(encoding="utf-8")]
    assert handlers, "expected at least one signal handler to guard"
    tests = [t.read_text(encoding="utf-8") for t in (ROOT / "tests").glob("test_*.py")]
    for path in handlers:
        pattern = re.compile(rf"\b{re.escape(path.stem)}\b")
        covered = any("SIGTERM" in text and pattern.search(text) for text in tests)
        assert covered, f"{path.relative_to(ROOT)} installs a signal handler with no SIGTERM test"


def _skill_step(label: str) -> str:
    text = _skill_text("functional-test")
    assert f"\n{label}." in text, f"functional-test skill lost step {label}"
    return re.split(r"\n(?:5[a-z]|6)\.", text.split(f"\n{label}.")[1])[0]


def test_functional_skill_pins_missing_key_verbatim_and_powershell_time_rules() -> None:
    assert "missing-key test" in _skill_step("5d")
    assert "verbatim" in _skill_step("5e")
    step_5f = " ".join(_skill_step("5f").split())
    assert "cast both sides with `[datetimeoffset]`" in step_5f
    assert "`[datetime]` is not enough" in step_5f


def test_functional_skill_step_anchors_fail_readably() -> None:
    for label in ("5g", "5h", "5k", "5l", "5m", "5n", "5o", "5p", "5t", "5u"):
        assert _skill_step(label).strip(), f"step {label} is empty"


def test_functional_skill_covers_required_config_and_secret_urls() -> None:
    config = _skill_step("5l")
    for need in ("env var", "deploy template", "safety-critical", "FAIL"):
        assert need in config, f"step 5l lost {need!r}"
    secrets = _skill_step("5m")
    for need in ("percent-encoded", "redirect", "URL", "both hex cases", "FAIL"):
        assert need in secrets, f"step 5m lost {need!r}"


def test_functional_skill_covers_rebased_test_preconditions() -> None:
    step = _skill_step("5n")
    for need in ("rebased", "precondition", "main changed", "FAIL"):
        assert need in step, f"step 5n lost {need!r}"


def test_functional_skill_covers_parity_and_socket_waits() -> None:
    socket = _skill_step("5o")
    for need in ("WebSocket", "expect_websocket", "FAIL"):
        assert need in socket, f"step 5o lost {need!r}"
    parity = _skill_step("5p")
    for need in ("full derived set", "hard-coded", "FAIL"):
        assert need in parity, f"step 5p lost {need!r}"


def test_functional_skill_covers_numeric_inputs_and_retry_state() -> None:
    numeric = _skill_step("5q")
    for need in ("nan", "inf", "negative", "before any side effect", "FAIL"):
        assert need in numeric, f"step 5q lost {need!r}"
    retry = _skill_step("5r")
    for need in ("state marker", "midway", "retry", "FAIL"):
        assert need in retry, f"step 5r lost {need!r}"


def test_functional_skill_covers_any_item_in_a_set() -> None:
    step = _skill_step("5s")
    for need in ("any", "every", "last item", "before each action", "FAIL"):
        assert need in step, f"step 5s lost {need!r}"


def test_functional_skill_covers_control_layer_stop_holes() -> None:
    step = _skill_step("5g")
    for need in ("raise", "`X`", "mid-tick", "new process", "held", "FAIL"):
        assert need in step


def test_functional_skill_covers_hanging_io_state_reads_and_model_choice() -> None:
    needs = {
        "5h": ("hang", "estop"),
        "5i": ("fixed sleep", "deadline"),
        "5j": ("safety-critical", "firmware", "downgrade"),
    }
    for label, words in needs.items():
        step = _skill_step(label)
        for need in words:
            assert need in step, f"step {label} lost {need!r}"


def _tester_prompts() -> list[str]:
    agents = [s for s in steps("functional-test") if "claude-code-action" in s.get("uses", "")]
    assert len(agents) == 2, "expected the tester step and its retry"
    return [s["with"]["prompt"] for s in agents]


def test_tester_prompts_never_ask_for_the_full_suite() -> None:
    for prompt in _tester_prompts():
        commands = re.findall(r"\bpytest\b[^`\n]*", prompt)
        assert commands
        for command in commands:
            assert "<test files>" in command, f"bare full-suite instruction: {command!r}"


def test_tester_prompts_cite_green_ci_and_call_a_timeout_infra() -> None:
    first, retry = (" ".join(p.split()) for p in _tester_prompts())
    rules = re.compile(r"Do not re-run the full test suite.*timed out\)`\.")
    shared = rules.search(first)
    assert shared, "tester prompt has no test-run rules"
    assert shared.group() in retry, "retry prompt must carry the same rules"
    for need in (
        "CI already passed it on head ${{ steps.gate.outputs.head }}",
        "${{ github.event.workflow_run.html_url }}",
        "replaces step 2 of the skill",
        "`timeout` at most 110000",
        "in the background",
        "A command that times out is never a FAIL",
        "`FUNCTIONAL-TEST: INFRA (<command> timed out)`",
    ):
        assert need in shared.group()


def test_functional_skill_never_asks_for_the_full_suite() -> None:
    text = _skill_text("functional-test")
    for command in re.findall(r"\bpytest\b[^`\n]*", text):
        assert "<test files>" in command
    assert "A command that times out is `INFRA`, never `FAIL`" in text


def test_reviewer_prompts_cite_green_ci_and_forbid_tests_and_linters() -> None:
    agents = [s for s in steps("review") if "claude-code-action" in s.get("uses", "")]
    assert len(agents) == 2, "expected the reviewer step and its retry"
    first, retry = (" ".join(s["with"]["prompt"].split()) for s in agents)
    rules = re.compile(r"Do not run tests or linters.*or a limitation\.")
    shared = rules.search(first)
    assert shared, "reviewer prompt has no test-run rule"
    assert shared.group() in retry, "retry prompt must carry the same rule"
    for need in (
        "CI already passed them on head ${{ steps.gate.outputs.head }}",
        "${{ github.event.workflow_run.html_url }}",
        "CI is the gate",
    ):
        assert need in shared.group()


def _agent_text(name: str) -> str:
    return " ".join(
        (ROOT / ".claude" / "agents" / f"{name}.md").read_text(encoding="utf-8").split()
    )


def test_builder_runs_functional_step_5_before_ready() -> None:
    text = _agent_text("builder")
    for need in (
        "run step 5 (5 to 5g) of the `functional-test` skill",
        "against your own diff",
        "the test that covers it, or `n/a: reason`",
    ):
        assert text.index(need) < text.index("Mark the PR ready")


def test_retros_are_batched_into_one_pr() -> None:
    lead = _agent_text("lead")
    assert "every one with `needs_retro: true`" in lead
    assert "once with all their numbers: one retro PR per run" in lead
    assert "Open one small PR for the whole batch" in _skill_text("retro")
    assert "Open one small PR for all of them" in _agent_text("retro-writer")
    for text in (lead, _skill_text("retro")):
        assert "only wording is fixed in place" in " ".join(text.split())
