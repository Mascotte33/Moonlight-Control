from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass

SAMPLE = re.compile(r"^(?P<name>[a-z_]+)\{(?P<labels>[^}]*)\}\s+(?P<value>\S+)$")


@dataclass(frozen=True)
class PhoneSends:
    total: float
    failed: float


def phone_sends(metrics_text: str) -> PhoneSends:
    totals = {
        "alertmanager_notifications_total": 0.0,
        "alertmanager_notifications_failed_total": 0.0,
    }
    for line in metrics_text.splitlines():
        match = SAMPLE.match(line.strip())
        if match and match["name"] in totals and 'integration="webhook"' in match["labels"]:
            totals[match["name"]] += float(match["value"])
    return PhoneSends(
        totals["alertmanager_notifications_total"],
        totals["alertmanager_notifications_failed_total"],
    )


def read_phone_sends(port: int) -> PhoneSends:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as reply:  # noqa: S310 - fixed loopback URL
        return phone_sends(reply.read().decode())
