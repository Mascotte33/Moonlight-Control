from __future__ import annotations

import base64
import binascii
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, Field, field_validator

PUSH_HOSTS = ("fcm.googleapis.com", "web.push.apple.com")
PUSH_DOMAINS = (".push.services.mozilla.com", ".notify.windows.com", ".push.apple.com")


def decode_key(value: str) -> bytes:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("not base64url") from exc


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(max_length=100)
    auth: str = Field(max_length=40)

    @field_validator("p256dh")
    @classmethod
    def valid_point(cls, value: str) -> str:
        raw = decode_key(value)
        if len(raw) != 65:
            raise ValueError("p256dh must be an uncompressed P-256 point")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        return value

    @field_validator("auth")
    @classmethod
    def valid_auth(cls, value: str) -> str:
        if len(decode_key(value)) != 16:
            raise ValueError("auth must be 16 bytes")
        return value


class Subscription(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: SubscriptionKeys


def push_origin_allowed(endpoint: str, test_origin: str | None) -> bool:
    if not endpoint.isascii() or not endpoint.isprintable() or " " in endpoint or "\\" in endpoint:
        return False
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError:
        return False
    if test_origin and f"{url.scheme}://{url.netloc}" == test_origin:
        return True
    host = url.hostname or ""
    return (
        url.scheme == "https"
        and "@" not in url.netloc
        and port in (None, 443)
        and (host in PUSH_HOSTS or host.endswith(PUSH_DOMAINS))
    )
