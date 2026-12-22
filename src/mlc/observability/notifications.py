from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass

SAMPLE = re.compile(r"^(?P<name>[a-z_]+)\{(?P<labels>[^}]*)\}\s+(?P<value>\S+)$")


@dataclass(frozen=True)
class TelegramSends:
    total: float
    failed: float


def telegram_sends(metrics_text: str) -> TelegramSends:
    totals = {
        "alertmanager_notifications_total": 0.0,
        "alertmanager_notifications_failed_total": 0.0,
    }
    for line in metrics_text.splitlines():
        match = SAMPLE.match(line.strip())
        if match and match["name"] in totals and 'integration="telegram"' in match["labels"]:
            totals[match["name"]] += float(match["value"])
    return TelegramSends(
        totals["alertmanager_notifications_total"],
        totals["alertmanager_notifications_failed_total"],
    )


def read_telegram_sends(port: int) -> TelegramSends:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as reply:  # noqa: S310 - fixed loopback URL
        return telegram_sends(reply.read().decode())
