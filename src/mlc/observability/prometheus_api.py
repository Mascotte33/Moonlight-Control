from __future__ import annotations

import json
import urllib.request
from typing import Any


class PrometheusApi:
    def __init__(self, port: int) -> None:
        self.base = f"http://127.0.0.1:{port}"

    def _get(self, path: str) -> Any:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=5) as reply:  # noqa: S310 - fixed loopback URL
            return json.loads(reply.read())["data"]

    def alerts(self, state: str | None = None) -> set[str]:
        return {
            a["labels"]["alertname"]
            for a in self._get("/api/v1/alerts")["alerts"]
            if state is None or a["state"] == state
        }

    def host_alerts(self, host: str, state: str) -> set[str]:
        return {
            a["labels"]["alertname"]
            for a in self._get("/api/v1/alerts")["alerts"]
            if a["labels"].get("host") == host and a["state"] == state
        }

    def target_up(self, instance: str) -> bool:
        targets = self._get("/api/v1/targets?state=active")["activeTargets"]
        return any(t["labels"].get("instance") == instance and t["health"] == "up" for t in targets)

    def agent_up(self) -> bool:
        targets = self._get("/api/v1/targets?state=active")["activeTargets"]
        return bool(targets) and all(t["health"] == "up" for t in targets)
