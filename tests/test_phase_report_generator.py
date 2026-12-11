import importlib.util
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))

import report_charts  # noqa: E402
import report_data  # noqa: E402
import report_process  # noqa: E402
import report_readme  # noqa: E402
import report_review  # noqa: E402

spec = importlib.util.spec_from_file_location("report_generate", CI / "report-generate.py")
generate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate)


def load(name):
    module_spec = importlib.util.spec_from_file_location(name.replace("-", "_"), CI / f"{name}.py")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


phase_report = load("phase-report")
pr_metrics = load("pr-metrics")


def row(pr, day, phase, rounds, green, cost=None):
    agents = {r: {"cost_usd": c} for r, c in (cost or {}).items()}
    return {
        "pr": pr,
        "merged_at": f"{day}T10:00:00Z",
        "phase": phase,
        "first_pass_ci": green,
        "fix_rounds": rounds,
        "blocking_findings": 1,
        "functional_fail": 0,
        "agents": agents,
    }


ROWS = [
    row(1, "2026-11-24", 1, 4, False, {"builder": 2.0}),
    row(2, "2026-11-29", 1, 8, False, {"builder": 3.0}),
    row(3, "2026-11-30", 1, 2, True, {"builder": 1.0, "reviewer": 0.5}),
    row(4, "2026-12-01", 1, 2, True),
]
PHASE2 = {
    **row(5, "2026-12-07", 2, 0, True, {"builder": 0.5, "lead": 0.25}),
    "merged_at": "2026-12-07T15:00:00Z",
}
PLAN = (
    "## Process changes log\nintro\n\n"
    "| Date | Phase | Change | Why | Metric |\n| --- | --- | --- | --- | --- |\n"
    "| 2026-11-30 | 1 | #1 thing | why | fix rounds per PR |\n"
    "| earlier | 1 | x | y | z |\n\n## Next\n"
)
CHANGES = report_process.parse_changes(PLAN)


def text(rows):
    return "\n".join(json.dumps(r) for r in rows)


def test_phase_stats_and_chart_data_per_phase():
    phases = report_data.by_phase(ROWS + [PHASE2])
    assert sorted(phases) == [1, 2]
    assert phases[1]["prs"] == 4 and phases[1]["fix_rounds"] == 16
    assert phases[1]["green_rate"] == 50
    assert phases[1]["cost"]["builder"] == 6.0
    assert phases[2]["cost"] == {"builder": 0.5, "lead": 0.25, "reviewer": 0, "tester": 0}


def test_single_phase_has_no_comparison_two_phases_do():
    assert report_data.comparison(report_data.by_phase(ROWS)) == []
    comp = report_data.comparison(report_data.by_phase(ROWS + [PHASE2]))[0]
    rounds = next(r for r in comp["rows"] if r["metric"] == "Fix rounds per PR")
    assert (comp["from"], comp["to"]) == (1, 2)
    assert rounds["before"] == 4.0 and rounds["after"] == 0 and rounds["diff"] == -4.0


def test_since_30_nov_uses_only_rows_on_or_after():
    since = report_data.since(ROWS)
    assert since["since"] == "2026-11-30"
    assert since["prs"] == 2 and since["fix_rounds"] == 4 and since["green_rate"] == 100


def test_days_carry_phase():
    days = report_data.by_day(ROWS + [PHASE2])
    assert [d["day"] for d in days][-1] == "2026-12-07"
    assert days[-1]["phase"] == 2


def test_process_changes_parsed_and_earlier_skipped():
    assert [c["date"] for c in CHANGES] == ["2026-11-30"]
    assert CHANGES[0]["metric"] == "fix rounds per PR"
    assert report_process.missing_metric([{"date": "d", "change": "c", "metric": ""}]) == ["d c"]


def test_every_plan_change_names_a_metric():
    changes = report_process.parse_changes((ROOT / "docs/plan.md").read_text(encoding="utf-8"))
    assert changes
    assert report_process.missing_metric(changes) == []


def test_quality_chart_marks_phases_and_changes_second_phase_added():
    one = report_charts.quality_chart(report_data.by_day(ROWS), CHANGES)
    two = report_charts.quality_chart(report_data.by_day(ROWS + [PHASE2]), CHANGES)
    assert one.count('class="phase"') == 1 and two.count('class="phase"') == 2
    assert one.count('class="change"') == 1
    assert "2026-12-07" in two and "2026-12-07" not in one


def test_cost_chart_one_line_per_agent_and_phase_label():
    svg = report_charts.cost_chart(report_data.by_phase(ROWS + [PHASE2]))
    assert svg.count('class="series"') == 4
    assert "phase 2" in svg


def test_readme_section_replaced_in_place():
    report = report_data.build(ROWS + [PHASE2], CHANGES)
    section = report_readme.render_section(report)
    assert "Phase 2" in section and "Since 2026-11-30" in section and "Difference" in section
    readme = "top\n\n" + report_readme.START + "old\n" + report_readme.END + "\nbottom\n"
    out = report_readme.replace_section(readme, section)
    assert out.startswith("top") and out.endswith("bottom\n") and "old" not in out
    assert report_readme.replace_section(out, section) == out


def test_readme_section_hides_cost_when_all_zero():
    free = [row(1, "2026-11-24", 1, 4, False), row(5, "2026-12-10", 2, 0, True)]
    section = report_readme.render_section(report_data.build(free, CHANGES))
    assert "Cost $" not in section and "cost.svg" not in section and "builder $" not in section


def test_malformed_input_rows_are_skipped():
    rows = report_data.read_rows('not json\n[1]\n{"merged_at": 5}\n' + json.dumps(ROWS[0]))
    assert len(rows) == 1
    assert report_data.row_cost({"agents": {"builder": "x"}}, "builder") == 0
    assert report_data.stats([{"merged_at": "2026-11-24T00:00:00Z"}])["prs"] == 1
    assert report_data.stats([])["green_rate"] == 0


def test_review_page_renders_template_with_data():
    page = report_review.render_review("<p>__PHASE__ __NEXT__ __DATA__</p>", {"a": "</script>"}, 2)
    assert "<p>2 3 " in page and "</script>" not in page


def make_root(tmp_path):
    for name in ("docs/plan.md", "README.md", "scripts/ci/review-page.html"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "docs/phase-1").mkdir(parents=True)
    shutil.copy(ROOT / "docs/phase-1/data.json", tmp_path / "docs/phase-1/data.json")
    return tmp_path


def snapshot(root):
    return {p: p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_generate_twice_gives_no_diff_and_phase2_row_adds_phase(tmp_path):
    root = make_root(tmp_path)
    generate.generate(root, text(ROWS))
    first = snapshot(root)
    generate.generate(root, text(ROWS))
    assert snapshot(root) == first
    generate.generate(root, text(ROWS + [PHASE2]))
    experiment = json.loads((root / "docs/experiment.json").read_text(encoding="utf-8"))
    assert sorted(experiment["phases"]) == ["1", "2"] and experiment["comparison"]
    assert "Phase 2" in (root / "README.md").read_text(encoding="utf-8")
    quality = (root / "docs/report/quality.svg").read_text(encoding="utf-8")
    assert quality.count('class="phase"') == 2
    assert "phase 2" in (root / "docs/report/cost.svg").read_text(encoding="utf-8")
    page = (root / "docs/phase-1/index.html").read_text(encoding="utf-8")
    assert "<title>Moonlight Control: przegląd fazy 1" in page


def token(stamp, cost, **kw):
    base = {"date": "2026-12-07", "role": "builder", "cost_usd": cost, "issue": 5, "pr": None}
    return {**base, **({"timestamp": stamp} if stamp else {}), **kw}


def test_token_rows_on_the_phase_start_day_split_by_time():
    second = {**row(2, "2026-12-07", 2, 0, True), "merged_at": "2026-12-07T15:00:00Z"}
    prs = [row(1, "2026-12-07", 1, 0, True), second]
    tokens = [token("2026-12-07T14:12:35Z", 1.0), token("2026-12-07T14:12:36Z", 2.0)]
    phases = {g["group"]: g for g in phase_report.aggregate(prs, tokens, "phase")}
    assert phases[1]["cost"]["builder"] == 1.0
    assert phases[2]["cost"]["builder"] == 2.0
    days = phase_report.aggregate(prs, tokens, "day")
    assert days[0]["cost"]["builder"] == 3.0


def test_date_only_and_malformed_token_rows_still_load():
    prs = [row(1, "2026-12-07", 1, 0, True)]
    tokens = [
        token(None, 1.5),
        token(5, 0.5),
        token(None, "2"),
        token(None, 9.0, date=7),
        token(None, 9.0, role=["x"]),
    ]
    groups = phase_report.aggregate(prs, tokens, "phase")
    assert groups[0]["cost"]["builder"] == 2.0


def test_phase_report_cost_is_non_zero_from_token_rows():
    info = {
        "number": 5,
        "title": "t",
        "merged_at": "2026-12-08T10:00:00Z",
        "labels": [],
        "head": {"ref": "claude/issue-5"},
    }
    metrics_row = pr_metrics.summarize(info, [], [], token_rows=[token(None, 1.25)])
    phases = report_data.by_phase([metrics_row])
    assert phases[3]["cost"]["builder"] == 1.25
