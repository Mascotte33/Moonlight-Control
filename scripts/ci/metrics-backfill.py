import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase import phase_of  # noqa: E402 - sibling script, not a package


def backfill(text):
    lines = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            lines.append(line)
            continue
        if isinstance(row, dict) and "phase" not in row and row.get("merged_at"):
            row["phase"] = phase_of(row["merged_at"])
            line = json.dumps(row)
        lines.append(line)
    return "".join(f"{line}\n" for line in lines)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    if path.exists():
        path.write_text(backfill(path.read_text(encoding="utf-8")), encoding="utf-8")
