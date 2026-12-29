from __future__ import annotations

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from own_port import start_on_own_port

from mlc.hub.alert_message import Alert
from mlc.hub.push_keys import VapidKey
from mlc.hub.push_sender import PushSender
from mlc.hub.subscription import Subscription
from mlc.hub.subscriptions import Subscriptions


def pem(curve=None) -> bytes:
    key = ec.generate_private_key(curve or ec.SECP256R1())
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def row(status="firing", name="MlcNoBot", fingerprint="f1", **changes) -> dict:
    return {
        "status": status,
        "labels": {"alertname": name, "host": "worker-1", "severity": "critical"},
        "annotations": {"summary": "No bot is running"},
        "startsAt": "2026-12-28T10:00:00Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "fingerprint": fingerprint,
    } | changes


def alert(*args, **changes) -> Alert:
    return Alert.model_validate(row(*args, **changes))


def make_sender(push, folder, *phones, **options) -> PushSender:
    key = VapidKey(ec.generate_private_key(ec.SECP256R1()), "mailto:admin@example.com")
    store = Subscriptions(folder / "subscriptions.json", key.public, push.origin)
    for name in phones:
        store.add(Subscription.model_validate(push.subscription(name)))
    options.setdefault("retry_delays_s", (0.01, 0.02, 0.04))
    return PushSender(key, store, **options)


def start_hub(hub, subscription):
    def launch(port):
        hub.port = port
        hub.start(subscription)
        return hub.proc

    start_on_own_port(launch, hub.work / "hub.log")
