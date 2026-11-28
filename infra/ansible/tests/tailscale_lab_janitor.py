import datetime
import json
import re

LAB_NAME = re.compile(r"mlc-(ts-mirror|ts|headscale|laptop)-[0-9a-f]{8}")
MAX_AGE = datetime.timedelta(hours=1)


def created(stamp: str) -> datetime.datetime:
    trimmed = re.sub(r"(\.\d{6})\d*", r"\1", stamp).replace("Z", "+00:00")
    return datetime.datetime.fromisoformat(trimmed)


def stale(sh, kind: list[str], now: datetime.datetime) -> list[str]:
    ids = sh("docker", *kind, "ls", "-aq" if kind == ["container"] else "-q", check=False)
    if not ids.stdout.split():
        return []
    found = sh("docker", *kind, "inspect", *ids.stdout.split(), check=False)
    names = []
    for item in json.loads(found.stdout or "[]"):
        name = item["Name"].lstrip("/")
        if LAB_NAME.fullmatch(name) and now - created(item["Created"]) > MAX_AGE:
            names.append(name)
    return names


def remove_stale_labs(sh, now: datetime.datetime | None = None) -> list[str]:
    now = now or datetime.datetime.now(datetime.UTC)
    containers = stale(sh, ["container"], now)
    for name in containers:
        sh("docker", "unpause", name, check=False)
    if containers:
        sh("docker", "rm", "-f", *containers, check=False)
    networks = stale(sh, ["network"], now)
    if networks:
        sh("docker", "network", "rm", *networks, check=False)
    return containers + networks
