from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


class InventoryError(LookupError):
    pass


@dataclass
class _Group:
    vars: dict = field(default_factory=dict)
    hosts: dict = field(default_factory=dict)
    children: set = field(default_factory=set)
    depth: int = 0


def _collect(name: str, group: object, groups: dict[str, _Group]) -> None:
    entry = groups.setdefault(name, _Group())
    if not isinstance(group, dict):
        return
    group_vars = group.get("vars")
    if isinstance(group_vars, dict):
        entry.vars.update(group_vars)
    hosts = group.get("hosts")
    if isinstance(hosts, dict):
        for host, own in hosts.items():
            entry.hosts.setdefault(host, {}).update(own if isinstance(own, dict) else {})
    children = group.get("children")
    if isinstance(children, dict):
        for child_name, child in children.items():
            entry.children.add(child_name)
            _collect(child_name, child, groups)


def _set_depths(groups: dict[str, _Group], top: list[str]) -> None:
    pending = [(name, 0 if name == "all" else 1) for name in top]
    while pending:
        name, depth = pending.pop()
        group = groups[name]
        if depth < group.depth or depth > len(groups):
            continue
        group.depth = depth
        pending.extend((child, depth + 1) for child in group.children)


def _member_groups(groups: dict[str, _Group], host: str) -> set[str]:
    member = {name for name, group in groups.items() if host in group.hosts}
    grew = True
    while grew:
        parents = {name for name, group in groups.items() if group.children & member}
        grew = not parents <= member
        member |= parents
    if member and "all" in groups:
        member.add("all")
    return member


def host_vars(inventory: Path, host: str) -> dict:
    try:
        data = yaml.safe_load(inventory.read_text())
    except yaml.YAMLError as exc:
        raise InventoryError(f"{inventory} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise InventoryError(f"{inventory} is not a YAML inventory of groups")
    groups: dict[str, _Group] = {}
    for name, group in data.items():
        _collect(name, group, groups)
    _set_depths(groups, list(data))
    member = _member_groups(groups, host)
    if not member:
        raise InventoryError(f"host {host!r} is not in {inventory}")
    merged: dict = {}
    for name in sorted(member, key=lambda n: (groups[n].depth, n)):
        merged.update(groups[name].vars)
    for name in sorted(member):
        merged.update(groups[name].hosts.get(host, {}))
    return merged
