"""OAuth / JWT auth wiring (WorkOS-style multi-issuer + PRM)."""

from __future__ import annotations

import json
import time
from typing import Any

from fastmcp.server.auth import AccessToken, RemoteAuthProvider, StaticTokenVerifier
from fastmcp.server.auth.auth import TokenVerifier
from fastmcp.server.auth.providers.jwt import JWTVerifier
from pydantic import AnyHttpUrl

from nanobanana_proxy.settings import Settings


class ChainedJWTVerifier(TokenVerifier):
    """Try multiple JWTVerifier instances (staging + production issuers)."""

    def __init__(self, verifiers: list[JWTVerifier], *, base_url: str | None) -> None:
        super().__init__(base_url=AnyHttpUrl(base_url) if base_url else None, required_scopes=None)
        self._verifiers = verifiers

    @property
    def scopes_supported(self) -> list[str]:
        return ["images.generate", "credentials.manage", "debug.images.generate"]

    async def verify_token(self, token: str) -> Any:
        for v in self._verifiers:
            at = await v.verify_token(token)
            if at is not None:
                return at
        return None


def build_auth(settings: Settings) -> Any:
    """Return AuthProvider for FastMCP."""
    base = str(settings.public_base_url).rstrip("/")
    audience = settings.mcp_resource_audience

    if settings.dev_static_mcp_tokens_json.strip():
        raw = json.loads(settings.dev_static_mcp_tokens_json)
        tokens = {}
        for tok, meta in raw.items():
            scopes = meta.get("scopes", [])
            sub = meta.get("sub", "dev")
            tokens[tok] = {
                "client_id": sub,
                "scopes": scopes,
                "sub": sub,
                "scope": " ".join(scopes),
            }
        return StaticTokenVerifier(tokens=tokens)

    entries = settings.issuer_entries()
    if not entries:
        raise RuntimeError(
            "Configure OAUTH_ISSUER_CONFIG_JSON or OAUTH_ISSUER_PAIRS, "
            "or set DEV_STATIC_MCP_TOKENS_JSON for local development."
        )

    verifiers: list[JWTVerifier] = []
    for e in entries:
        v = JWTVerifier(
            jwks_uri=e.jwks_uri,
            issuer=e.issuer,
            audience=audience,
            algorithm="RS256",
            base_url=AnyHttpUrl(base),
        )
        v._cache_ttl = 600  # MVP: 10 minutes JWKS cache
        verifiers.append(v)

    inner = ChainedJWTVerifier(verifiers, base_url=base)
    auth_servers = settings.authorization_servers()
    if not auth_servers:
        auth_servers = [AnyHttpUrl(e.issuer) for e in entries]

    return RemoteAuthProvider(
        token_verifier=inner,
        authorization_servers=auth_servers,
        base_url=base,
        scopes_supported=["images.generate", "credentials.manage", "debug.images.generate"],
    )


def build_chained_jwt_verifier(settings: Settings) -> ChainedJWTVerifier | None:
    """JWT chain for verifying bearer strings (Authorization header or connect cookie)."""
    if settings.dev_static_mcp_tokens_json.strip():
        return None
    entries = settings.issuer_entries()
    if not entries:
        return None
    base = str(settings.public_base_url).rstrip("/")
    audience = settings.mcp_resource_audience
    verifiers: list[JWTVerifier] = []
    for e in entries:
        v = JWTVerifier(
            jwks_uri=e.jwks_uri,
            issuer=e.issuer,
            audience=audience,
            algorithm="RS256",
            base_url=AnyHttpUrl(base),
        )
        v._cache_ttl = 600
        verifiers.append(v)
    return ChainedJWTVerifier(verifiers, base_url=base)


async def verify_access_token_string(settings: Settings, token: str) -> AccessToken | None:
    """Validate a raw access token (e.g. from browser cookie) the same way as Bearer auth."""
    if not token.strip():
        return None
    if settings.dev_static_mcp_tokens_json.strip():
        raw = json.loads(settings.dev_static_mcp_tokens_json)
        meta = raw.get(token)
        if not meta:
            return None
        scopes = meta.get("scopes", [])
        expires_at = meta.get("expires_at")
        if expires_at is not None and expires_at < time.time():
            return None
        return AccessToken(
            token=token,
            client_id=str(meta.get("client_id", meta.get("sub", "dev"))),
            scopes=scopes,
            expires_at=expires_at,
            claims=meta if isinstance(meta, dict) else {},
        )
    chain = build_chained_jwt_verifier(settings)
    if chain is None:
        return None
    return await chain.verify_token(token)
