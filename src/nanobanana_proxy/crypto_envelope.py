"""Envelope encryption for Gemini API keys (KMS or dev Fernet)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.cloud.kms_v1 import KeyManagementServiceClient
from pydantic import SecretStr

from nanobanana_proxy.settings import Settings


class KeyEncryption(Protocol):
    async def encrypt(self, user_id: str, key_version: int, plaintext: SecretStr) -> bytes: ...
    async def decrypt(self, user_id: str, key_version: int, blob: bytes) -> SecretStr: ...


def _aad(user_id: str, key_version: int) -> bytes:
    return f"{user_id}:{key_version}".encode("utf-8")


class DevFernetEnvelope:
    """Development-only encryption using a static master key (not for prod)."""

    def __init__(self, master: SecretStr) -> None:
        from cryptography.fernet import Fernet

        self._fernet = Fernet(master.get_secret_value().encode("utf-8"))

    async def encrypt(self, user_id: str, key_version: int, plaintext: SecretStr) -> bytes:
        inner = json.dumps(
            {
                "u": user_id,
                "kv": key_version,
                "p": plaintext.get_secret_value(),
            }
        ).encode("utf-8")
        return self._fernet.encrypt(inner)

    async def decrypt(self, user_id: str, key_version: int, blob: bytes) -> SecretStr:
        raw = self._fernet.decrypt(blob)
        data = json.loads(raw.decode("utf-8"))
        if data["u"] != user_id or data["kv"] != key_version:
            raise ValueError("AAD mismatch for dev envelope")
        return SecretStr(data["p"])


class KmsAesEnvelope:
    """Production: AES-GCM for data, DEK wrapped with Cloud KMS."""

    def __init__(self, kms_key_name: str) -> None:
        # User sets GCP_KMS_KEY_NAME to a CryptoKey resource name (no version suffix).
        self._kms_key_name = kms_key_name.rstrip("/")
        self._client = KeyManagementServiceClient()

    @property
    def _crypto_key_version_name(self) -> str:
        """Encrypt/Decrypt require a CryptoKeyVersion resource name (primary = .../1)."""
        if "/cryptoKeyVersions/" in self._kms_key_name:
            return self._kms_key_name
        return f"{self._kms_key_name}/cryptoKeyVersions/1"

    async def ping(self) -> None:
        """Verify KMS API can read the configured CryptoKey (readiness)."""

        def _run() -> None:
            self._client.get_crypto_key(name=self._kms_key_name)

        await asyncio.to_thread(_run)

    def _wrap_dek(self, dek: bytes) -> bytes:
        response = self._client.encrypt(
            request={"name": self._crypto_key_version_name, "plaintext": dek}
        )
        return response.ciphertext

    def _unwrap_dek(self, wrapped: bytes) -> bytes:
        response = self._client.decrypt(
            request={"name": self._crypto_key_version_name, "ciphertext": wrapped}
        )
        return response.plaintext

    async def encrypt(self, user_id: str, key_version: int, plaintext: SecretStr) -> bytes:
        dek = AESGCM.generate_key(bit_length=256)
        wrapped_dek = await asyncio.to_thread(self._wrap_dek, dek)
        aes = AESGCM(dek)
        nonce = os.urandom(12)
        pt = plaintext.get_secret_value().encode("utf-8")
        ct = aes.encrypt(nonce, pt, _aad(user_id, key_version))
        return json.dumps(
            {
                "v": 1,
                "wd": base64.b64encode(wrapped_dek).decode("ascii"),
                "n": base64.b64encode(nonce).decode("ascii"),
                "c": base64.b64encode(ct).decode("ascii"),
            }
        ).encode("utf-8")

    async def decrypt(self, user_id: str, key_version: int, blob: bytes) -> SecretStr:
        outer = json.loads(blob.decode("utf-8"))
        dek = await asyncio.to_thread(self._unwrap_dek, base64.b64decode(outer["wd"]))
        aes = AESGCM(dek)
        nonce = base64.b64decode(outer["n"])
        ct = base64.b64decode(outer["c"])
        pt = aes.decrypt(nonce, ct, _aad(user_id, key_version))
        return SecretStr(pt.decode("utf-8"))


def build_key_encryption(settings: Settings) -> KeyEncryption:
    if settings.kms_key_name:
        return KmsAesEnvelope(settings.kms_key_name)
    if settings.dev_encryption_master_key is None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key()
        return DevFernetEnvelope(SecretStr(key.decode("ascii")))
    return DevFernetEnvelope(settings.dev_encryption_master_key)
