START = "<!-- phase-report:start -->"
END = "<!-- phase-report:end -->"


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def stat_row(label, s):
    return [
        label,
        s["prs"],
        f"{s['first_run_green']} of {s['prs']}",
        s["fix_rounds"],
        s["fix_rounds_per_pr"],
        s["blocking_findings"],
        s["functional_fail"],
        round(sum(s["cost"].values()), 2),
    ]


def render_section(report):
    header = ["", "PRs", "First-run green", "Fix rounds", "Per PR", "Blocking", "FAIL", "Cost $"]
    rows = [stat_row(f"Phase {p}", s) for p, s in report["phases"].items()]
    rows.append(stat_row(f"Since {report['since']['since']}", report["since"]))
    parts = [START, "### Generated phase report", table(header, rows)]
    for comp in report["comparison"]:
        body = [[r["metric"], r["before"], r["after"], f"{r['diff']:+g}"] for r in comp["rows"]]
        parts += [
            f"**Phase {comp['from']} vs phase {comp['to']}**",
            table(["Metric", f"Phase {comp['from']}", f"Phase {comp['to']}", "Difference"], body),
        ]
    parts += [
        "![Quality per day](docs/report/quality.svg)",
        "![Cost per agent per phase](docs/report/cost.svg)",
        "**Process changes**",
        table(
            ["Date", "Phase", "Change", "Metric it should move"],
            [[c["date"], c["phase"], c["change"], c["metric"]] for c in report["changes"]],
        ),
        END,
    ]
    return "\n\n".join(parts)


def replace_section(readme, section):
    if START in readme and END in readme:
        head, rest = readme.split(START, 1)
        return head + section + rest.split(END, 1)[1]
    return readme.rstrip("\n") + "\n\n" + section + "\n"
