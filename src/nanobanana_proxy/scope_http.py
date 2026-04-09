"""HTTP-layer scope checks for /connect routes."""

from __future__ import annotations

from fastmcp.server.auth import AccessToken
from starlette.exceptions import HTTPException


def require_scope(token: AccessToken | None, scope: str) -> None:
    if token is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    if scope not in set(token.scopes):
        raise HTTPException(status_code=403, detail="Insufficient scope")
