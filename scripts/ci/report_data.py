import json
from collections import defaultdict

from phase import phase_of

ROLES = ("builder", "lead", "reviewer", "tester")
SINCE = "2026-11-30"


def read_rows(text):
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("merged_at"), str):
            rows.append(row)
    return rows


def row_phase(row, later=()):
    return phase_of(row["merged_at"], later)


def row_cost(row, role):
    agents = row.get("agents")
    agent = agents.get(role) if isinstance(agents, dict) else None
    return (agent.get("cost_usd") or 0) if isinstance(agent, dict) else 0


def stats(rows):
    count = len(rows)
    rounds = sum(r.get("fix_rounds") or 0 for r in rows)
    green = sum(bool(r.get("first_pass_ci")) for r in rows)
    return {
        "prs": count,
        "first_run_green": green,
        "green_rate": round(100 * green / count) if count else 0,
        "fix_rounds": rounds,
        "fix_rounds_per_pr": round(rounds / count, 1) if count else 0,
        "blocking_findings": sum(r.get("blocking_findings") or 0 for r in rows),
        "functional_fail": sum(r.get("functional_fail") or 0 for r in rows),
        "cost": {role: round(sum(row_cost(r, role) for r in rows), 2) for role in ROLES},
    }


def grouped(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return dict(sorted(groups.items()))


def by_phase(rows, later=()):
    groups = grouped(rows, lambda r: row_phase(r, later))
    return {p: stats(g) for p, g in groups.items()}


def by_day(rows, later=()):
    out = []
    for day, group in grouped(rows, lambda r: r["merged_at"][:10]).items():
        out.append({"day": day, "phase": row_phase(group[0], later), **stats(group)})
    return out


def since(rows, day=SINCE):
    return {"since": day, **stats([r for r in rows if r["merged_at"][:10] >= day])}


def comparison(phases):
    numbers = sorted(phases)
    if len(numbers) < 2:
        return []
    first, last = phases[numbers[-2]], phases[numbers[-1]]
    metrics = (
        ("PRs", "prs"),
        ("First-run green %", "green_rate"),
        ("Fix rounds per PR", "fix_rounds_per_pr"),
        ("Blocking findings", "blocking_findings"),
        ("Functional FAIL", "functional_fail"),
    )
    table = [
        {"metric": name, "before": first[k], "after": last[k], "diff": round(last[k] - first[k], 1)}
        for name, k in metrics
    ]
    for role in ROLES:
        a, b = first["cost"][role], last["cost"][role]
        table.append({"metric": f"{role} $", "before": a, "after": b, "diff": round(b - a, 2)})
    return [{"from": numbers[-2], "to": numbers[-1], "rows": table}]


def build(rows, changes, later=()):
    phases = by_phase(rows, later)
    return {
        "phases": {str(p): s for p, s in phases.items()},
        "days": by_day(rows, later),
        "since": since(rows),
        "comparison": comparison(phases),
        "changes": changes,
    }
