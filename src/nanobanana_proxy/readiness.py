"""Deep /readyz checks: Firestore, KMS, GCS, JWKS."""

from __future__ import annotations

from typing import Any

import httpx

from nanobanana_proxy.crypto_envelope import KmsAesEnvelope
from nanobanana_proxy.gcs_ops import GcsImageStore
from nanobanana_proxy.settings import Settings
from nanobanana_proxy.store import NanobananaStore


async def run_deep_readiness(
    *,
    settings: Settings,
    store: NanobananaStore,
    key_enc: Any,
    gcs: GcsImageStore | None,
) -> tuple[bool, list[str]]:
    """Return (all_ok, list of error messages for failed checks)."""
    errors: list[str] = []

    try:
        await store.ping_firestore()
    except Exception as e:
        errors.append(f"firestore: {e}")

    if isinstance(key_enc, KmsAesEnvelope):
        try:
            await key_enc.ping()
        except Exception as e:
            errors.append(f"kms: {e}")

    if gcs is not None:
        try:
            await gcs.ping()
        except Exception as e:
            errors.append(f"gcs: {e}")

    if settings.dev_static_mcp_tokens_json.strip():
        pass
    else:
        try:
            await _ping_jwks(settings)
        except Exception as e:
            errors.append(f"jwks: {e}")

    return (not errors, errors)


async def _ping_jwks(settings: Settings) -> None:
    entries = settings.issuer_entries()
    if not entries:
        return
    uri = entries[0].jwks_uri
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(uri)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or "keys" not in data:
            raise ValueError("JWKS response missing keys")
