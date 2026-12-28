from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints


class Alert(BaseModel):
    status: Literal["firing", "resolved"]
    labels: dict[str, str]
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: Annotated[str, StringConstraints(min_length=1, max_length=64)]  # noqa: N815 Alertmanager field name
    fingerprint: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,32}$")]

    @property
    def key(self) -> tuple[str, str, str]:
        return self.fingerprint, self.status, self.startsAt

    def message(self) -> bytes:
        return json.dumps(
            {
                "status": self.status,
                "alert": self.labels.get("alertname", "Unnamed alert")[:100],
                "worker": self.labels.get("host", "no worker")[:100],
                "summary": self.annotations.get("summary", "")[:300],
                "tag": self.fingerprint,
            }
        ).encode()
