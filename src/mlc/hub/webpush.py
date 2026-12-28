from __future__ import annotations

import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from mlc.hub.push_keys import public_point

RECORD_SIZE = 4096
LAST_RECORD = b"\x02"


def derive(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(hashes.SHA256(), length, salt, info).derive(secret)


def content_keys(
    shared: bytes, auth: bytes, receiver: bytes, sender: bytes, salt: bytes
) -> tuple[bytes, bytes]:
    secret = derive(auth, shared, b"WebPush: info\0" + receiver + sender, 32)
    key = derive(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    return key, derive(salt, secret, b"Content-Encoding: nonce\0", 12)


def encrypt(
    message: bytes,
    receiver: bytes,
    auth: bytes,
    *,
    private: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    private = private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    sender = public_point(private.public_key())
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver)
    key, nonce = content_keys(private.exchange(ec.ECDH(), peer), auth, receiver, sender, salt)
    header = salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(sender)]) + sender
    return header + AESGCM(key).encrypt(nonce, message + LAST_RECORD, None)
