import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase import load_starts, phase_of  # noqa: E402 - sibling script, not a package

spec = importlib.util.spec_from_file_location("agent_costs", HERE / "agent-costs.py")
costs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(costs)


def run_count(agents):
    if not isinstance(agents, dict):
        return 0
    return sum(costs.number(a.get("runs")) for a in agents.values() if isinstance(a, dict))


def fill_agents(row, token_rows):
    if not isinstance(row.get("pr"), int):
        return
    agents = costs.agent_costs(token_rows, row["pr"], row.get("issue"))
    if agents and run_count(agents) >= run_count(row.get("agents")):
        row["agents"] = agents
        row["agent_runs"] = run_count(agents)


def parse(line):
    try:
        return json.loads(line)
    except ValueError:
        return None


def pr_of(row):
    return row.get("pr") if isinstance(row, dict) and isinstance(row.get("pr"), int) else None


def recorded(text):
    return {pr_of(parse(line)) for line in text.splitlines()} - {None}


def append_missing(text, new_text):
    seen = recorded(text)
    lines = text.splitlines()
    for line in new_text.splitlines():
        pr = pr_of(parse(line))
        if pr is not None and pr not in seen:
            seen.add(pr)
            lines.append(line)
    return "".join(f"{line}\n" for line in lines)


def backfill(text, token_rows=(), later=()):
    lines = []
    for line in text.splitlines():
        row = parse(line)
        if isinstance(row, dict):
            before = dict(row)
            if row.get("merged_at"):
                row["phase"] = phase_of(row["merged_at"], later)
            fill_agents(row, token_rows)
            if row != before:
                line = json.dumps(row)
        lines.append(line)
    return "".join(f"{line}\n" for line in lines)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    tokens = Path(sys.argv[2]).read_text(encoding="utf-8") if len(sys.argv) > 2 else ""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for new in map(Path, sys.argv[3:]):
        if new.exists():
            text = append_missing(text, new.read_text(encoding="utf-8"))
    if text:
        rows = costs.read_token_rows(tokens)
        path.write_text(backfill(text, rows, load_starts()), encoding="utf-8")
