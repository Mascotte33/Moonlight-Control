from __future__ import annotations

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from hub_push_kit import pem

from mlc.hub.push_keys import VapidKey, load_vapid_key
from mlc.hub.subscription import decode_key
from mlc.hub.token import HubTokenError
from mlc.hub.webpush import encrypt

RFC8291_BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS"
    "6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qu"
    "lcy4a-fN"
)


def test_encryption_matches_the_rfc_8291_example():
    sender = int.from_bytes(decode_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big")
    body = encrypt(
        b"When I grow up, I want to be a watermelon",
        decode_key(
            "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
        ),
        decode_key("BTBZMqHH6r4Tts7J_aSIgg"),
        private=ec.derive_private_key(sender, ec.SECP256R1()),
        salt=decode_key("DGv6ra1nlYgDCS1FRnbzlw"),
    )
    assert base64.urlsafe_b64encode(body).rstrip(b"=").decode() == RFC8291_BODY


def test_each_message_has_its_own_salt_and_sender_key():
    point = decode_key(VapidKey(ec.generate_private_key(ec.SECP256R1()), "mailto:a@b.c").public)
    first, second = (encrypt(b"same", point, b"0" * 16) for _ in range(2))
    assert first[:16] != second[:16]
    assert first[21:86] != second[21:86]


def test_the_vapid_token_is_signed_for_the_push_service_only():
    private = ec.generate_private_key(ec.SECP256R1())
    key = VapidKey(private, "mailto:admin@example.com")
    header = key.authorization("https://fcm.googleapis.com/fcm/send/secret-id")
    token, shown = header.removeprefix("vapid t=").split(", k=")
    assert shown == key.public
    head, claims, signature = token.split(".")
    raw = decode_key(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    private.public_key().verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert json.loads(decode_key(head)) == {"typ": "JWT", "alg": "ES256"}
    body = json.loads(decode_key(claims))
    assert body["aud"] == "https://fcm.googleapis.com"
    assert body["sub"] == "mailto:admin@example.com"
    assert 0 < body["exp"] - time.time() <= 24 * 3600


def test_a_key_file_outside_the_repo_loads(tmp_path):
    file = tmp_path / "vapid.pem"
    file.write_bytes(pem())
    assert len(decode_key(load_vapid_key(str(file), "mailto:a@b.c").public)) == 65


@pytest.mark.parametrize(
    ("content", "reason"),
    [(b"", "PEM"), (b"\xff\xfe", "PEM"), (b"not a key", "PEM"), (pem(ec.SECP384R1()), "P-256")],
)
def test_a_bad_key_file_is_refused_without_showing_it(tmp_path, content, reason):
    file = tmp_path / "vapid.pem"
    file.write_bytes(content)
    with pytest.raises(HubTokenError, match=reason) as error:
        load_vapid_key(str(file), "mailto:a@b.c")
    assert "BEGIN" not in str(error.value)


def test_a_key_in_the_repo_missing_or_with_a_bad_subject_is_refused(tmp_path):
    (tmp_path / "vapid.pem").write_bytes(pem())
    with pytest.raises(HubTokenError):
        load_vapid_key(str(tmp_path / "vapid.pem"), "mailto:a@b.c", tmp_path)
    with pytest.raises(HubTokenError):
        load_vapid_key(str(tmp_path / "absent.pem"), "mailto:a@b.c")
    with pytest.raises(HubTokenError, match="SUBJECT"):
        load_vapid_key(str(tmp_path / "vapid.pem"), "admin")
