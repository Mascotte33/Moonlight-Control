import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report_charts  # noqa: E402 - sibling scripts, not a package
import report_data  # noqa: E402
import report_process  # noqa: E402
import report_readme  # noqa: E402
import report_review  # noqa: E402
from phase import load_starts  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def generate(root, metrics_text, later=()):
    root = Path(root)
    changes = report_process.parse_changes((root / "docs/plan.md").read_text(encoding="utf-8"))
    report = report_data.build(report_data.read_rows(metrics_text), changes, later)
    phases = {int(p): s for p, s in report["phases"].items()}
    write(root / "docs/report/quality.svg", report_charts.quality_chart(report["days"], changes))
    write(root / "docs/report/cost.svg", report_charts.cost_chart(phases))
    write(root / "docs/experiment.json", json.dumps(report, indent=1, sort_keys=True) + "\n")
    readme = root / "README.md"
    write(
        readme,
        report_readme.replace_section(
            readme.read_text(encoding="utf-8"), report_readme.render_section(report)
        ),
    )
    template = root / "scripts/ci/review-page.html"
    for data_file in sorted(root.glob("docs/phase-*/data.json")):
        number = int(data_file.parent.name.split("-")[1])
        page = report_review.render_review(
            template.read_text(encoding="utf-8"),
            json.loads(data_file.read_text(encoding="utf-8")),
            number,
        )
        write(data_file.parent / "index.html", page)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("metrics")
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    generate(args.root, Path(args.metrics).read_text(encoding="utf-8"), load_starts())


if __name__ == "__main__":
    main()
