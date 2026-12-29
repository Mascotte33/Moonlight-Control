from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urlsplit

import httpx

from mlc.hub.alert_message import Alert
from mlc.hub.push_keys import VapidKey
from mlc.hub.subscription import Subscription, decode_key
from mlc.hub.subscriptions import Subscriptions
from mlc.hub.webpush import encrypt

log = logging.getLogger("mlc.hub.push")

GONE = (404, 410)
ATTEMPT_TIMEOUT_S = 3.0
# Alertmanager abandons a webhook call after 10 s at the earliest.
DEADLINE_S = 8.0
RETRY_DELAYS_S = (0.5, 1.0, 2.0)
REMEMBER_S = 3600.0
MESSAGE_TTL_S = 86400


class PushSender:
    def __init__(
        self,
        key: VapidKey,
        subscriptions: Subscriptions,
        *,
        deadline_s: float = DEADLINE_S,
        retry_delays_s: tuple[float, ...] = RETRY_DELAYS_S,
    ) -> None:
        self.key = key
        self.subscriptions = subscriptions
        self.deadline_s = deadline_s
        self.retry_delays_s = retry_delays_s
        self._sent: dict[tuple, float] = {}

    async def send(self, alerts: list[Alert]) -> bool:
        receivers = self.subscriptions.all()
        if not alerts:
            return True
        if not receivers:
            log.warning("no phone is subscribed to alerts")
            return False
        now = time.monotonic()
        self._sent = {k: at for k, at in self._sent.items() if now - at < REMEMBER_S}
        todo = {
            (receiver.endpoint, *alert.key): (receiver, alert)
            for alert in alerts
            for receiver in receivers
        }
        async with httpx.AsyncClient(timeout=ATTEMPT_TIMEOUT_S, trust_env=False) as client:
            tasks = [
                asyncio.create_task(self._deliver(client, key, receiver, alert))
                for key, (receiver, alert) in todo.items()
                if key not in self._sent
            ]
            if not tasks:
                return True
            done, late = await asyncio.wait(tasks, timeout=self.deadline_s)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
        if late:
            log.warning("%d push deliveries ran out of time", len(late))
        return not late and all([self._outcome(task) for task in done])

    @staticmethod
    def _outcome(task: asyncio.Task) -> bool:
        if error := task.exception():
            log.error("push delivery failed: %s", type(error).__name__)
            return False
        return task.result()

    async def _deliver(
        self, client: httpx.AsyncClient, key: tuple, receiver: Subscription, alert: Alert
    ) -> bool:
        host = urlsplit(receiver.endpoint).hostname
        for delay in (*self.retry_delays_s, None):
            reason = await self._attempt(client, receiver, alert)
            if reason in GONE:
                log.info("push subscription on %s is gone, removed", host)
                self._forget(receiver)
                return True
            if isinstance(reason, int) and 200 <= reason < 300:
                self._sent[key] = time.monotonic()
                return True
            retry = not isinstance(reason, int) or reason == 429 or reason >= 500
            if delay is None or not retry:
                break
            await asyncio.sleep(delay)
        log.warning("push to %s failed: %s", host, reason)
        return False

    async def _attempt(
        self, client: httpx.AsyncClient, receiver: Subscription, alert: Alert
    ) -> int | str:
        body = encrypt(
            alert.message(), decode_key(receiver.keys.p256dh), decode_key(receiver.keys.auth)
        )
        try:
            async with client.stream(
                "POST",
                receiver.endpoint,
                content=body,
                headers={
                    "Authorization": self.key.authorization(receiver.endpoint),
                    "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream",
                    "TTL": str(MESSAGE_TTL_S),
                    "Topic": alert.fingerprint,
                    "Urgency": "high",
                },
            ) as response:
                return response.status_code
        except httpx.HTTPError as exc:
            return type(exc).__name__

    def _forget(self, receiver: Subscription) -> None:
        try:
            self.subscriptions.remove(receiver.endpoint)
        except OSError as exc:
            log.error("could not remove a push subscription: %s", exc.strerror)
