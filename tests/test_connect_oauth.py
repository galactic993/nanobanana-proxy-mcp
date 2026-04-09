"""Tests for browser connect token verification and OAuth scope helpers."""

from __future__ import annotations

import json

import pytest

from nanobanana_proxy.auth_factory import verify_access_token_string
from nanobanana_proxy.connect_oauth import connect_oauth_scope_effective
from nanobanana_proxy.settings import Settings


@pytest.mark.asyncio
async def test_verify_dev_static_round_trip(monkeypatch: pytest.MonkeyPatch):
    raw = {
        "devtok": {
            "scopes": ["credentials.manage", "images.generate"],
            "sub": "user-1",
            "client_id": "user-1",
        }
    }
    monkeypatch.setenv("DEV_STATIC_MCP_TOKENS_JSON", json.dumps(raw))
    s = Settings()
    at = await verify_access_token_string(s, "devtok")
    assert at is not None
    assert at.claims.get("sub") == "user-1"
    assert "credentials.manage" in at.scopes


def test_scope_effective_appends_credentials_manage(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONNECT_BROWSER_OAUTH_SCOPE", "openid profile")
    s = Settings()
    out = connect_oauth_scope_effective(s)
    parts = out.split()
    assert "credentials.manage" in parts
    assert "openid" in parts


def test_connect_browser_redirect_uri_matches_spec_path(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.com")
    s = Settings()
    assert s.connect_browser_oauth_redirect_uri == "https://example.com/connect/nanobanana/oauth/callback"


def test_connect_browser_oauth_configured_requires_all_endpoints(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONNECT_BROWSER_OAUTH_CLIENT_ID", "c")
    monkeypatch.setenv("CONNECT_BROWSER_OAUTH_AUTHORIZATION_ENDPOINT", "https://idp/authorize")
    monkeypatch.setenv("CONNECT_BROWSER_OAUTH_TOKEN_ENDPOINT", "https://idp/token")
    s = Settings()
    assert s.connect_browser_oauth_configured is True
    monkeypatch.delenv("CONNECT_BROWSER_OAUTH_AUTHORIZATION_ENDPOINT", raising=False)
    monkeypatch.delenv("CONNECT_BROWSER_OAUTH_TOKEN_ENDPOINT", raising=False)
    s2 = Settings()
    assert s2.connect_browser_oauth_configured is False
