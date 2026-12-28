from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TARGETS = Path("infra/observability/targets/agents.json")
log = logging.getLogger(__name__)


class TargetsError(ValueError):
    pass


@dataclass(frozen=True)
class Worker:
    name: str
    url: str


def valid_target(target: object) -> bool:
    if not isinstance(target, str):
        return False
    host, sep, port = target.rpartition(":")
    return bool(sep and host and port.isdigit() and 0 < int(port) < 65536) and "/" not in target


def group_workers(group: object) -> list[Worker]:
    if not isinstance(group, dict):
        return []
    labels = group.get("labels")
    targets = group.get("targets")
    label = labels.get("worker") if isinstance(labels, dict) else None
    if not isinstance(label, str) or not label or not isinstance(targets, list):
        return []
    good = [t for t in targets if valid_target(t)]
    if len(good) == 1:
        return [Worker(label, f"http://{good[0]}")]
    return [Worker(f"{label}@{t}", f"http://{t}") for t in good]


def load_workers(path: Path) -> list[Worker]:
    try:
        groups = json.loads(path.read_text())
    except OSError as exc:
        raise TargetsError(f"targets file {path} is not readable: {exc.strerror}") from exc
    except ValueError as exc:
        raise TargetsError(f"targets file {path} is not JSON: {exc}") from exc
    if not isinstance(groups, list):
        raise TargetsError(f"targets file {path} must be a list of target groups")
    workers: dict[str, Worker] = {}
    for index, group in enumerate(groups):
        found = group_workers(group)
        if not found:
            log.warning(
                "targets file %s: group %d skipped (needs labels.worker and host:port targets)",
                path,
                index,
            )
        for worker in found:
            if worker.name in workers:
                log.warning("targets file %s: duplicate worker %s skipped", path, worker.name)
                continue
            workers[worker.name] = worker
    return list(workers.values())
