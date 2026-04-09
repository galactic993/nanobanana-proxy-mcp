"""Browser connect flow for Gemini API key (CSRF + fragment elicitation id)."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from pydantic import SecretStr
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from nanobanana_proxy.connect_auth import resolve_connect_access_token
from nanobanana_proxy.crypto_envelope import KeyEncryption
from nanobanana_proxy.ids import elicitation_id_hash
from nanobanana_proxy.scope_http import require_scope
from nanobanana_proxy.store import NanobananaStore
from nanobanana_proxy.settings import Settings
from starlette.exceptions import HTTPException


def _csrf_secret(settings: Settings) -> bytes:
    return settings.tenant_hash_salt.get_secret_value().encode("utf-8")


def new_csrf_token(settings: Settings) -> str:
    raw = secrets.token_hex(16)
    sig = hmac.new(_csrf_secret(settings), raw.encode(), hashlib.sha256).hexdigest()[:16]
    return f"{raw}.{sig}"


def verify_csrf(settings: Settings, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    raw, sig = token.rsplit(".", 1)
    expect = hmac.new(_csrf_secret(settings), raw.encode(), hashlib.sha256).hexdigest()[:16]
    return secrets.compare_digest(sig, expect)


CONNECT_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/><title>Connect Nano Banana</title></head>
<body data-show-form="%(show_form)s" data-oauth="%(oauth_enabled)s">
<h1>Connect Gemini API Key</h1>
<p id="msg">Loading…</p>
<p id="auth-actions"></p>
<form id="f" method="post" style="display:none">
  <input type="hidden" name="csrf_token" id="csrf"/>
  <input type="hidden" name="elicitation_id" id="elicitation"/>
  <label>Gemini API Key <input name="api_key" type="password" required autocomplete="off"/></label>
  <button type="submit">Save</button>
</form>
<script>
(function(){
  var showForm = document.body.getAttribute('data-show-form') === '1';
  var oauthOn = document.body.getAttribute('data-oauth') === '1';
  var elicit = null;
  var h = location.hash || '';
  var m = h.match(/elicitationId=([^&]+)/);
  if (m) elicit = decodeURIComponent(m[1]);
  if (!elicit) elicit = sessionStorage.getItem('nb_elicit');
  else sessionStorage.setItem('nb_elicit', elicit);
  if (!elicit) {
    document.getElementById('msg').textContent =
      'Open this page from your MCP client link (missing elicitationId in URL fragment).';
    return;
  }
  document.getElementById('elicitation').value = elicit;
  document.getElementById('csrf').value = '%(csrf)s';
  if (showForm) {
    document.getElementById('msg').textContent = 'Enter your Gemini API key.';
    document.getElementById('f').style.display = 'block';
    return;
  }
  document.getElementById('msg').textContent =
    'Sign in with the same account you use for this MCP server (credentials.manage scope).';
  if (oauthOn) {
    var a = document.createElement('a');
    a.href = '/connect/nanobanana/login';
    a.textContent = 'Sign in';
    document.getElementById('auth-actions').appendChild(a);
  } else {
    document.getElementById('msg').textContent +=
      ' Configure CONNECT_BROWSER_OAUTH_* on the server, or open this URL from an MCP client that sends Authorization: Bearer.';
  }
})();
</script>
</body></html>"""


async def connect_page(request: Request, settings: Settings) -> HTMLResponse:
    token = await resolve_connect_access_token(request, settings)
    authed = False
    if token is not None:
        try:
            require_scope(token, "credentials.manage")
            authed = True
        except HTTPException:
            authed = False

    csrf = new_csrf_token(settings)
    html = CONNECT_HTML % {
        "csrf": csrf,
        "show_form": "1" if authed else "0",
        "oauth_enabled": "1" if settings.connect_browser_oauth_configured else "0",
    }
    resp = HTMLResponse(html)
    secure = request.url.hostname not in ("localhost", "127.0.0.1")
    resp.set_cookie(
        key="nb_csrf",
        value=csrf,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=600,
        path="/connect/nanobanana",
    )
    return resp


async def connect_submit(
    request: Request,
    *,
    settings: Settings,
    store: NanobananaStore,
    key_enc: KeyEncryption,
) -> Response:
    token = await resolve_connect_access_token(request, settings)
    try:
        require_scope(token, "credentials.manage")
    except HTTPException as e:
        return HTMLResponse(
            "<p>Authentication or scope denied. credentials.manage is required to save credentials.</p>",
            status_code=e.status_code,
        )

    sub = token.claims.get("sub") if token and token.claims else None
    if not sub:
        return HTMLResponse("<p>Missing OAuth subject (sub).</p>", status_code=401)

    form = await request.form()
    elicitation_raw = str(form.get("elicitation_id") or "")
    api_key = SecretStr(str(form.get("api_key") or ""))
    csrf_form = str(form.get("csrf_token") or "")
    cookie_csrf = request.cookies.get("nb_csrf")

    if not verify_csrf(settings, csrf_form) or csrf_form != cookie_csrf:
        return HTMLResponse("<p>CSRF validation failed.</p>", status_code=403)

    if not elicitation_raw or not api_key.get_secret_value():
        return HTMLResponse("<p>Missing fields.</p>", status_code=400)

    e_hash = elicitation_id_hash(elicitation_raw)
    user_id = await store.claim_elicitation_if_user_matches(e_hash, sub)
    if not user_id:
        return RedirectResponse("/connect/nanobanana/callback?error=invalid", status_code=303)

    blob = await key_enc.encrypt(user_id, 1, api_key)
    await store.save_credential(user_id, blob, key_version=1)

    return RedirectResponse("/connect/nanobanana/callback?ok=1", status_code=303)


def connect_callback(request: Request) -> HTMLResponse:
    err = request.query_params.get("error")
    if err:
        return HTMLResponse(f"<p>Connection failed: {err}</p>")
    if request.query_params.get("ok"):
        return HTMLResponse("<p>Credentials saved. Return to your MCP client and run generate_image again.</p>")
    return HTMLResponse("<p>Unknown state.</p>")


async def connect_status(
    request: Request,
    *,
    settings: Settings,
    store: NanobananaStore,
    rate,
) -> JSONResponse:
    token = await resolve_connect_access_token(request, settings)
    try:
        require_scope(token, "credentials.manage")
    except HTTPException as e:
        return JSONResponse(
            {"error": e.detail},
            status_code=e.status_code,
        )

    sub = token.claims.get("sub") if token and token.claims else None
    if not sub:
        return JSONResponse({"error": "missing sub"}, status_code=401)

    from nanobanana_proxy.http_extra import client_ip

    ip = client_ip(request, settings)
    if not rate.allow(f"{sub}:{ip}"):
        return JSONResponse({"error": "rate_limited"}, status_code=429)

    st = await store.get_credential_status(sub)
    return JSONResponse({"status": st})
