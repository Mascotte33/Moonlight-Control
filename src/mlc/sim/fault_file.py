from __future__ import annotations

from pathlib import Path

from mlc.contract import _load

ERROR = "error"


def safety_rules() -> frozenset[str]:
    schema = _load("state.v1.schema.json")
    return frozenset(schema["properties"]["safety"]["properties"]["tripped"]["items"]["enum"])


FAULTS = safety_rules() | {ERROR}


def read_fault(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        fault = path.read_text().strip()
    except FileNotFoundError:
        return None
    if fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}, expected one of {sorted(FAULTS)}")
    return fault
