"""Resolve MCP access token from Authorization header or browser connect cookie."""

from __future__ import annotations

from fastmcp.server.auth import AccessToken
from fastmcp.server.dependencies import get_access_token
from starlette.requests import Request

from nanobanana_proxy.auth_factory import verify_access_token_string
from nanobanana_proxy.settings import Settings

CONNECT_ACCESS_COOKIE = "nb_connect_at"


async def resolve_connect_access_token(
    request: Request,
    settings: Settings,
) -> AccessToken | None:
    bearer = get_access_token()
    if bearer is not None:
        return bearer
    raw = request.cookies.get(CONNECT_ACCESS_COOKIE)
    if not raw:
        return None
    return await verify_access_token_string(settings, raw)
