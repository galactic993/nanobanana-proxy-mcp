"""Identifiers and hashing helpers."""

from __future__ import annotations

import hashlib
import secrets
from functools import lru_cache

from nanobanana_proxy.settings import get_settings


def new_request_id() -> str:
    return secrets.token_hex(16)


def new_elicitation_id() -> str:
    """256-bit CSPRNG token (URL-safe)."""
    return secrets.token_urlsafe(32)


def elicitation_id_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@lru_cache
def user_id_hash(user_id: str) -> str:
    s = get_settings()
    material = f"{user_id}:{s.tenant_hash_salt.get_secret_value()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def prompt_fingerprint(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()
