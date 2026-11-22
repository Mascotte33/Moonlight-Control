"""Load and validate the versioned bot <-> agent contract (see contract/)."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_VERSION = 1


class ContractError(ValueError):
    """A message does not match the contract."""


def _schema_dir() -> Path:
    here = Path(__file__).resolve().parent
    for candidate in (here / "contract_schemas", here.parents[1] / "contract"):
        if (candidate / "state.v1.schema.json").exists():
            return candidate
    raise FileNotFoundError("contract schemas not found")


@cache
def _load(name: str) -> dict[str, Any]:
    return json.loads((_schema_dir() / name).read_text())


@cache
def _validator(kind: str) -> Draft202012Validator:
    if kind == "state":
        schema = _load("state.v1.schema.json")
    else:
        root = _load("command.v1.schema.json")
        schema = {"$schema": root["$schema"], "$defs": root["$defs"], "$ref": f"#/$defs/{kind}"}
    return Draft202012Validator(schema)


def validate(kind: str, message: dict[str, Any]) -> dict[str, Any]:
    """Validate a 'state', 'command' or 'reply' message; return it unchanged or raise."""
    if kind not in ("state", "command", "reply"):
        raise ValueError(f"unknown message kind: {kind}")
    version = message.get("schema_version") if isinstance(message, dict) else None
    if version != SCHEMA_VERSION:
        raise ContractError(f"incompatible schema_version {version!r}, expected {SCHEMA_VERSION}")
    errors = sorted(_validator(kind).iter_errors(message), key=lambda e: list(e.path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.path) or "<root>"
        raise ContractError(f"{kind} invalid at {where}: {first.message}")
    return message
