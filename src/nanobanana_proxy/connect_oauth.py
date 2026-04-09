"""Browser OAuth (PKCE) for /connect — sets nb_connect_at cookie after code exchange."""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from nanobanana_proxy.auth_factory import verify_access_token_string
from nanobanana_proxy.connect_auth import CONNECT_ACCESS_COOKIE
from nanobanana_proxy.settings import Settings

PKCE_VERIFIER_COOKIE = "nb_oauth_cv"
PKCE_STATE_COOKIE = "nb_oauth_st"


def _pkce_challenge_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _cookie_secure(request: Request) -> bool:
    return request.url.hostname not in ("localhost", "127.0.0.1")


def _connect_cookies(request: Request, max_age: int) -> dict[str, Any]:
    return {
        "path": "/connect/nanobanana",
        "httponly": True,
        "secure": _cookie_secure(request),
        "samesite": "lax",
        "max_age": max_age,
    }


def connect_oauth_scope_effective(settings: Settings) -> str:
    parts = [p for p in settings.connect_browser_oauth_scope.split() if p]
    if "credentials.manage" not in parts:
        parts.append("credentials.manage")
    return " ".join(parts)


async def connect_oauth_login(request: Request, settings: Settings) -> Response:
    if not settings.connect_browser_oauth_configured:
        return RedirectResponse("/connect/nanobanana", status_code=302)

    verifier, challenge = _pkce_challenge_pair()
    state = secrets.token_urlsafe(32)
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": settings.connect_browser_oauth_client_id.strip(),
        "redirect_uri": settings.connect_browser_oauth_redirect_uri,
        "scope": connect_oauth_scope_effective(settings),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": str(settings.mcp_resource_audience),
    }
    auth_ep = settings.connect_browser_oauth_authorization_endpoint.strip()
    url = f"{auth_ep}?{urlencode(params)}"
    resp = RedirectResponse(url, status_code=302)
    ck = _connect_cookies(request, 600)
    resp.set_cookie(PKCE_VERIFIER_COOKIE, verifier, **ck)
    resp.set_cookie(PKCE_STATE_COOKIE, state, **ck)
    return resp


async def connect_oauth_callback(request: Request, settings: Settings) -> Response:
    err = request.query_params.get("error")
    if err:
        return RedirectResponse(
            f"/connect/nanobanana/callback?error=oauth_{err}",
            status_code=303,
        )

    code = request.query_params.get("code")
    state_q = request.query_params.get("state")
    cv = request.cookies.get(PKCE_VERIFIER_COOKIE)
    st = request.cookies.get(PKCE_STATE_COOKIE)
    if not code or not state_q or not cv or not st or state_q != st:
        return RedirectResponse("/connect/nanobanana/callback?error=oauth_state", status_code=303)

    body: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.connect_browser_oauth_redirect_uri,
        "client_id": settings.connect_browser_oauth_client_id.strip(),
        "code_verifier": cv,
    }
    sec = settings.connect_browser_oauth_client_secret
    if sec is not None and sec.get_secret_value():
        body["client_secret"] = sec.get_secret_value()

    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(
            settings.connect_browser_oauth_token_endpoint.strip(),
            data=body,
            headers={"Accept": "application/json"},
        )
    if r.status_code >= 400:
        return RedirectResponse("/connect/nanobanana/callback?error=oauth_token", status_code=303)

    data = r.json()
    access = data.get("access_token")
    if not access or not isinstance(access, str):
        return RedirectResponse("/connect/nanobanana/callback?error=oauth_token", status_code=303)

    v = await verify_access_token_string(settings, access)
    if v is None:
        return RedirectResponse("/connect/nanobanana/callback?error=oauth_jwt", status_code=303)
    if "credentials.manage" not in set(v.scopes):
        return RedirectResponse("/connect/nanobanana/callback?error=oauth_scope", status_code=303)

    expires = data.get("expires_in")
    max_age = min(int(expires), 3600) if expires is not None else 3600

    resp = RedirectResponse("/connect/nanobanana", status_code=303)
    ck = _connect_cookies(request, max_age)
    resp.set_cookie(CONNECT_ACCESS_COOKIE, access, **ck)
    resp.delete_cookie(PKCE_VERIFIER_COOKIE, path="/connect/nanobanana")
    resp.delete_cookie(PKCE_STATE_COOKIE, path="/connect/nanobanana")
    return resp


def connect_oauth_logout(request: Request) -> Response:
    resp = RedirectResponse("/connect/nanobanana", status_code=302)
    resp.delete_cookie(CONNECT_ACCESS_COOKIE, path="/connect/nanobanana")
    return resp
