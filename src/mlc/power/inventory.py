from __future__ import annotations

from pathlib import Path

import yaml


class InventoryError(LookupError):
    pass


def _walk(group: object, inherited: dict, host: str, found: list[dict]) -> None:
    if not isinstance(group, dict):
        return
    group_vars = group.get("vars")
    merged = {**inherited, **(group_vars if isinstance(group_vars, dict) else {})}
    hosts = group.get("hosts")
    if isinstance(hosts, dict) and host in hosts:
        own = hosts[host]
        found.append({**merged, **(own if isinstance(own, dict) else {})})
    children = group.get("children")
    if isinstance(children, dict):
        for child in children.values():
            _walk(child, merged, host, found)


def host_vars(inventory: Path, host: str) -> dict:
    try:
        data = yaml.safe_load(inventory.read_text())
    except yaml.YAMLError as exc:
        raise InventoryError(f"{inventory} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise InventoryError(f"{inventory} is not a YAML inventory of groups")
    found: list[dict] = []
    for group in data.values():
        _walk(group, {}, host, found)
    if not found:
        raise InventoryError(f"host {host!r} is not in {inventory}")
    merged: dict = {}
    for entry in found:
        merged.update(entry)
    return merged
