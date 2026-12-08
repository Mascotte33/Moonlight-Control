import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase import phase_of  # noqa: E402 - sibling script, not a package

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


def backfill(text, token_rows=()):
    lines = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            lines.append(line)
            continue
        if isinstance(row, dict):
            before = dict(row)
            if "phase" not in row and row.get("merged_at"):
                row["phase"] = phase_of(row["merged_at"])
            fill_agents(row, token_rows)
            if row != before:
                line = json.dumps(row)
        lines.append(line)
    return "".join(f"{line}\n" for line in lines)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    tokens = Path(sys.argv[2]).read_text(encoding="utf-8") if len(sys.argv) > 2 else ""
    if path.exists():
        text = path.read_text(encoding="utf-8")
        path.write_text(backfill(text, costs.read_token_rows(tokens)), encoding="utf-8")
