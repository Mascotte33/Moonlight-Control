from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from mlc.power.inventory import InventoryError, host_vars

CANARY_GROUP = "canary"
TARGET_GROUP = "laptops"
DEFAULT_AGENT_PORT = 8787


@dataclass(frozen=True)
class Host:
    name: str
    address: str
    port: int


def _walk(group: object, out: list[str], seen_groups: set[int]) -> None:
    if not isinstance(group, dict) or id(group) in seen_groups:
        return
    seen_groups.add(id(group))
    hosts = group.get("hosts")
    if isinstance(hosts, dict):
        out.extend(name for name in hosts if name not in out)
    children = group.get("children")
    if isinstance(children, dict):
        for child in children.values():
            _walk(child, out, seen_groups)


def _find_group(data: object, name: str) -> list[dict]:
    found: list[dict] = []
    if not isinstance(data, dict):
        return found
    for key, group in data.items():
        if not isinstance(group, dict):
            continue
        if key == name:
            found.append(group)
        children = group.get("children")
        if isinstance(children, dict):
            found.extend(_find_group(children, name))
    return found


def group_hosts(data: object, name: str) -> list[str]:
    out: list[str] = []
    seen: set[int] = set()
    for group in _find_group(data, name):
        _walk(group, out, seen)
    return out


def _host(inventory: Path, name: str) -> Host:
    found = host_vars(inventory, name)
    address = found.get("ansible_host") or name
    port = found.get("agent_service_port", DEFAULT_AGENT_PORT)
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise InventoryError(
            f"host {name!r}: agent_service_port must be a port number, got {port!r}"
        )
    return Host(name, str(address), port)


def rollout_order(inventory: Path) -> list[Host]:
    try:
        data = yaml.safe_load(inventory.read_text())
    except yaml.YAMLError as exc:
        raise InventoryError(f"{inventory} is not valid YAML: {exc}") from exc
    canary = group_hosts(data, CANARY_GROUP)
    targets = group_hosts(data, TARGET_GROUP)
    if len(canary) != 1:
        raise InventoryError(
            f"{inventory} must have exactly one host in group {CANARY_GROUP!r}, found {canary}"
        )
    if canary[0] not in targets:
        raise InventoryError(
            f"canary host {canary[0]!r} is not in group {TARGET_GROUP!r} of {inventory}"
        )
    ordered = canary + [name for name in targets if name != canary[0]]
    return [_host(inventory, name) for name in ordered]
