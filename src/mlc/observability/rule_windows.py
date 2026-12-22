from __future__ import annotations

import re
from pathlib import Path

import yaml

from mlc.observability.errors import FaultSimError

UNITS = {"s": 1, "m": 60, "h": 3600}


def seconds(duration: str) -> int:
    match = re.fullmatch(r"(\d+)([smh])", duration)
    if not match:
        raise FaultSimError(f"unsupported rule duration {duration!r}")
    return int(match[1]) * UNITS[match[2]]


def rule_windows(rules_file: Path) -> dict[str, int]:
    groups = yaml.safe_load(rules_file.read_text())["groups"]
    return {r["alert"]: seconds(r.get("for", "0s")) for g in groups for r in g["rules"]}
