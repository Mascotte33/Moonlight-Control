from __future__ import annotations

import json
import sys
from pathlib import Path

REQUIRED: dict[str, type] = {"ok": bool, "released": bool, "checks": list, "firmware": list}


def report_problems(path: Path) -> list[str]:
    try:
        report = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return [f"unreadable report {path}: {exc}"]
    if not isinstance(report, dict):
        return [f"report is {type(report).__name__}, not an object"]
    problems = [
        f"{key!r} missing or not {kind.__name__}"
        for key, kind in REQUIRED.items()
        if not isinstance(report.get(key), kind)
    ]
    if not problems and not report["checks"]:
        problems.append("'checks' is empty")
    return problems


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m mlc.hil.report_check <hil-smoke.json>")
    problems = report_problems(Path(args[0]))
    for p in problems:
        print(f"FAIL {p}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":  # pragma: no cover
    main()
