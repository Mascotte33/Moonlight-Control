from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_private_key,
)

from mlc.hub.token import REPO_ROOT, HubTokenError, outside_repo

NAME = "MLC_HUB_VAPID_KEY_FILE"
JWT_LIFETIME_S = 12 * 3600


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def public_point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


@dataclass(frozen=True)
class VapidKey:
    private: ec.EllipticCurvePrivateKey
    subject: str

    @property
    def public(self) -> str:
        return b64url(public_point(self.private.public_key()))

    def authorization(self, endpoint: str) -> str:
        url = urlsplit(endpoint)
        claims = {
            "aud": f"{url.scheme}://{url.netloc}",
            "exp": int(time.time()) + JWT_LIFETIME_S,
            "sub": self.subject,
        }
        signed = ".".join(
            b64url(json.dumps(part, separators=(",", ":")).encode())
            for part in ({"typ": "JWT", "alg": "ES256"}, claims)
        )
        der = self.private.sign(signed.encode(), ec.ECDSA(hashes.SHA256()))
        signature = b"".join(n.to_bytes(32, "big") for n in decode_dss_signature(der))
        return f"vapid t={signed}.{b64url(signature)}, k={self.public}"


def load_vapid_key(file: str | None, subject: str, repo_root=REPO_ROOT) -> VapidKey:
    path = outside_repo(NAME, file, "key", repo_root)
    if not subject.startswith(("mailto:", "https:")):
        raise HubTokenError("MLC_HUB_VAPID_SUBJECT must start with mailto: or https:")
    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except OSError as exc:
        raise HubTokenError(f"{NAME}={file!r} is not readable: {exc.strerror}") from exc
    except (ValueError, TypeError) as exc:
        raise HubTokenError(f"{NAME}={file!r} is not an unencrypted PEM private key") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise HubTokenError(f"{NAME}={file!r} must hold a P-256 key")
    return VapidKey(key, subject)
