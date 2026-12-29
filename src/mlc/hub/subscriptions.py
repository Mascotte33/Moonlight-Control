from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from pydantic import ValidationError

from mlc.hub.subscription import Subscription, push_origin_allowed
from mlc.hub.token import HubTokenError

log = logging.getLogger("mlc.hub.push")

MAX_SUBSCRIPTIONS = 20


class TooManySubscriptions(Exception):
    pass


class Subscriptions:
    def __init__(self, path: Path, vapid_public: str, test_origin: str | None = None) -> None:
        self.path = path
        self.vapid_public = vapid_public
        self.test_origin = test_origin
        self._rows = self._load()

    def all(self) -> list[Subscription]:
        return list(self._rows.values())

    def allowed(self, endpoint: str) -> bool:
        return push_origin_allowed(endpoint, self.test_origin)

    def add(self, subscription: Subscription) -> None:
        rows = {**self._rows, subscription.endpoint: subscription}
        if len(rows) > MAX_SUBSCRIPTIONS:
            raise TooManySubscriptions
        self._save(rows)

    def remove(self, endpoint: str) -> None:
        if endpoint in self._rows:
            self._save({k: v for k, v in self._rows.items() if k != endpoint})

    def _save(self, rows: dict[str, Subscription]) -> None:
        stored = [row.model_dump() | {"vapid": self.vapid_public} for row in rows.values()]
        handle, name = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".")
        try:
            with os.fdopen(handle, "w") as file:
                json.dump(stored, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(name, self.path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
        self._rows = rows

    def _load(self) -> dict[str, Subscription]:
        where = f"MLC_HUB_SUBSCRIPTIONS_FILE={str(self.path)!r}"
        if not self.path.parent.is_dir():
            raise HubTokenError(f"{where} refused: its folder does not exist")
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise HubTokenError(f"{where} is not readable: {exc.strerror}") from exc
        except ValueError as exc:
            raise HubTokenError(f"{where} is not valid JSON") from exc
        if not isinstance(data, list):
            raise HubTokenError(f"{where} must hold a list")
        rows = {}
        for index, item in enumerate(data):
            try:
                row = Subscription.model_validate(item)
            except ValidationError:
                log.warning("skipped malformed push subscription %d", index)
                continue
            if not self.allowed(row.endpoint):
                log.warning("skipped push subscription %d on an unknown push service", index)
                continue
            if item.get("vapid") != self.vapid_public:
                log.warning("skipped push subscription %d made for another VAPID key", index)
                continue
            rows[row.endpoint] = row
        return rows
