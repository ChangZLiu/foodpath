"""FieldEncryptor adapters (design D17). Envelope format: version byte | len(wrapped key) u16 | wrapped key | nonce | AES-GCM
ciphertext. The encryption context (user id + field) is bound as AES-GCM associated data and, for KMS, as the KMS
encryption context, so a blob copied to another user or field does not decrypt."""
from __future__ import annotations

import json
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_V1 = b"\x01"


def _aad(context: dict[str, str]) -> bytes:
    return json.dumps(context, sort_keys=True, separators=(",", ":")).encode()


def _seal(data_key: bytes, wrapped: bytes, plaintext: bytes, context: dict) -> bytes:
    nonce = os.urandom(12)
    return _V1 + struct.pack(">H", len(wrapped)) + wrapped + nonce + AESGCM(data_key).encrypt(nonce, plaintext, _aad(context))


def _split(blob: bytes) -> tuple[bytes, bytes, bytes]:
    if blob[:1] != _V1:
        raise ValueError("unknown envelope version")
    (n,) = struct.unpack(">H", blob[1:3])
    wrapped = blob[3:3 + n]
    return wrapped, blob[3 + n:15 + n], blob[15 + n:]


class LocalEncryptor:
    """Tests and local development only: a fixed key wraps per-message data keys with AES-GCM."""

    def __init__(self, key: bytes | None = None):
        self.kek = AESGCM(key or AESGCM.generate_key(bit_length=256))

    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> bytes:
        dk = AESGCM.generate_key(bit_length=256)
        n = os.urandom(12)
        return _seal(dk, n + self.kek.encrypt(n, dk, _aad(context)), plaintext, context)

    def decrypt(self, blob: bytes, context: dict[str, str]) -> bytes:
        wrapped, nonce, ct = _split(blob)
        dk = self.kek.decrypt(wrapped[:12], wrapped[12:], _aad(context))
        return AESGCM(dk).decrypt(nonce, ct, _aad(context))


class KmsEncryptor:
    """KMS envelope encryption: GenerateDataKey per write, Decrypt per read (≈ $1/month at v1 volumes)."""

    def __init__(self, key_id: str, client=None):
        import boto3
        self.key_id = key_id
        self.kms = client or boto3.client("kms")

    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> bytes:
        r = self.kms.generate_data_key(KeyId=self.key_id, KeySpec="AES_256", EncryptionContext=context)
        return _seal(r["Plaintext"], r["CiphertextBlob"], plaintext, context)

    def decrypt(self, blob: bytes, context: dict[str, str]) -> bytes:
        wrapped, nonce, ct = _split(blob)
        dk = self.kms.decrypt(CiphertextBlob=wrapped, EncryptionContext=context)["Plaintext"]
        return AESGCM(dk).decrypt(nonce, ct, _aad(context))


def seal_json(crypto, value: dict, user_id: str, field: str) -> bytes | None:
    """Encrypt a JSON value bound to (user, field); empty values are not stored at all."""
    if not value:
        return None
    return crypto.encrypt(json.dumps(value, separators=(",", ":")).encode(), {"user_id": user_id, "field": field})


def open_json(crypto, blob, user_id: str, field: str) -> dict:
    if blob is None:
        return {}
    raw = bytes(blob.value if hasattr(blob, "value") else blob)
    return json.loads(crypto.decrypt(raw, {"user_id": user_id, "field": field}))
