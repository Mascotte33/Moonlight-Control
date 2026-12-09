START = "<!-- phase-report:start -->"
END = "<!-- phase-report:end -->"


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def stat_row(label, s, with_cost):
    row = [
        label,
        s["prs"],
        f"{s['first_run_green']} of {s['prs']}",
        s["fix_rounds"],
        s["fix_rounds_per_pr"],
        s["blocking_findings"],
        s["functional_fail"],
    ]
    return row + [round(sum(s["cost"].values()), 2)] if with_cost else row


def render_section(report):
    with_cost = any(sum(s["cost"].values()) for s in report["phases"].values())
    header = ["", "PRs", "First-run green", "Fix rounds", "Per PR", "Blocking", "FAIL"]
    header += ["Cost $"] if with_cost else []
    rows = [stat_row(f"Phase {p}", s, with_cost) for p, s in report["phases"].items()]
    rows.append(stat_row(f"Since {report['since']['since']}", report["since"], with_cost))
    parts = [START, "### Generated phase report", table(header, rows)]
    for comp in report["comparison"]:
        body = [
            [r["metric"], r["before"], r["after"], f"{r['diff']:+g}"]
            for r in comp["rows"]
            if with_cost or not r["metric"].endswith(" $")
        ]
        parts += [
            f"**Phase {comp['from']} vs phase {comp['to']}**",
            table(["Metric", f"Phase {comp['from']}", f"Phase {comp['to']}", "Difference"], body),
        ]
    parts.append("![Quality per day](docs/report/quality.svg)")
    if with_cost:
        parts.append("![Cost per agent per phase](docs/report/cost.svg)")
    parts.append(END)
    return "\n\n".join(parts)


def replace_section(readme, section):
    if START in readme and END in readme:
        head, rest = readme.split(START, 1)
        return head + section + rest.split(END, 1)[1]
    return readme.rstrip("\n") + "\n\n" + section + "\n"
