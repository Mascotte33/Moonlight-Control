import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase import load_starts, phase_of  # noqa: E402 - sibling script, not a package

ROLES = ("lead", "builder", "tester", "reviewer")


def read_rows(text):
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return dict(sorted(groups.items()))


def moment(row):
    stamp = row.get("timestamp")
    return stamp if isinstance(stamp, str) else row["date"]


def cost_per_agent(token_rows):
    totals = dict.fromkeys(ROLES, 0.0)
    for row in token_rows:
        role, cost = row.get("role"), row.get("cost_usd")
        if role in ROLES and isinstance(cost, int | float):
            totals[role] += cost
    return {role: round(total, 2) for role, total in totals.items()}


def aggregate(pr_rows, token_rows, by, later=()):
    key_pr = {
        "phase": lambda r: phase_of(r["merged_at"], later),
        "day": lambda r: r["merged_at"][:10],
    }
    key_tok = {"phase": lambda r: phase_of(moment(r), later), "day": lambda r: moment(r)[:10]}
    pr_rows = [r for r in pr_rows if r.get("merged_at")]
    token_rows = [r for r in token_rows if isinstance(r.get("date"), str)]
    costs = group(token_rows, key_tok[by])
    out = []
    for name, rows in group(pr_rows, key_pr[by]).items():
        count = len(rows)
        out.append(
            {
                "group": name,
                "prs": count,
                "first_run_green": sum(bool(r["first_pass_ci"]) for r in rows),
                "fix_rounds": sum(r["fix_rounds"] for r in rows),
                "fix_rounds_per_pr": round(sum(r["fix_rounds"] for r in rows) / count, 1),
                "blocking_findings": sum(r["blocking_findings"] for r in rows),
                "functional_fail": sum(r["functional_fail"] for r in rows),
                "cost": cost_per_agent(costs.get(name, [])),
            }
        )
    return out


def render(title, rows):
    head = (
        f"{title} | PRs | first-run green | fix rounds | per PR | blocking | FAIL | "
        + " | ".join(f"{r} $" for r in ROLES)
    )
    lines = [head]
    for r in rows:
        green = f"{r['first_run_green']} of {r['prs']}"
        costs = " | ".join(f"{r['cost'][role]:.2f}" for role in ROLES)
        lines.append(
            f"{r['group']} | {r['prs']} | {green} | {r['fix_rounds']} | {r['fix_rounds_per_pr']}"
            f" | {r['blocking_findings']} | {r['functional_fail']} | {costs}"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("metrics")
    parser.add_argument("--tokens")
    args = parser.parse_args()
    pr_rows = read_rows(Path(args.metrics).read_text(encoding="utf-8"))
    tokens = Path(args.tokens).read_text(encoding="utf-8") if args.tokens else ""
    token_rows = read_rows(tokens)
    later = load_starts()
    print(render("phase", aggregate(pr_rows, token_rows, "phase", later)))
    print()
    print(render("day", aggregate(pr_rows, token_rows, "day", later)))


if __name__ == "__main__":
    main()
