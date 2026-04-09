"""FastMCP server: generate_image + HTTP routes."""

from __future__ import annotations

import time

import structlog
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import mcp.types as mcp_types
from fastmcp import FastMCP
from fastmcp.server.auth import require_scopes
from fastmcp.server.dependencies import TokenClaim
from fastmcp.tools import ToolResult
from mcp.shared.exceptions import UrlElicitationRequiredError
from mcp.types import CallToolResult, ElicitRequestURLParams, TextContent
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from nanobanana_proxy import metrics
from nanobanana_proxy.auth_factory import build_auth
from nanobanana_proxy.connect_oauth import (
    connect_oauth_callback,
    connect_oauth_login,
    connect_oauth_logout,
)
from nanobanana_proxy.connect_pages import (
    connect_callback,
    connect_page,
    connect_status,
    connect_submit,
)
from nanobanana_proxy.crypto_envelope import build_key_encryption
from nanobanana_proxy.errors import AppError, ErrorCode, HTTP_STATUS
from nanobanana_proxy.gcs_ops import GcsImageStore
from nanobanana_proxy.gemini import GeminiClient
from nanobanana_proxy.http_extra import (
    HttpsOnlyMiddleware,
    SecurityHeadersMiddleware,
    UserRateLimiter,
    client_ip,
    is_internal_ip,
)
from nanobanana_proxy.ids import (
    elicitation_id_hash,
    new_elicitation_id,
    new_request_id,
    prompt_fingerprint,
    user_id_hash,
)
from nanobanana_proxy.policy import scan_prompt
from nanobanana_proxy.readiness import run_deep_readiness
from nanobanana_proxy.settings import Settings, get_settings
from nanobanana_proxy.store import NanobananaStore
from nanobanana_proxy.validation import GenerateImageInput, active_model_allowlist


@dataclass
class AppState:
    settings: Settings
    store: NanobananaStore
    gemini: GeminiClient
    key_enc: Any
    gcs: GcsImageStore | None
    status_rate: UserRateLimiter
    gen_rate_user: UserRateLimiter


_state: AppState | None = None

_slog = structlog.get_logger(__name__)


class ErrorToolResult(ToolResult):
    """ToolResult that serializes with isError=true."""

    def to_mcp_result(
        self,
    ) -> (
        list[mcp_types.ContentBlock]
        | tuple[list[mcp_types.ContentBlock], dict[str, Any]]
        | CallToolResult
    ):
        return CallToolResult(
            content=self.content,
            structuredContent=self.structured_content,
            isError=True,
            **({"_meta": self.meta} if self.meta is not None else {}),
        )


def get_state() -> AppState:
    assert _state is not None
    return _state


async def _raise_credential_elicitation(st: AppState, user_id: str) -> None:
    eid = new_elicitation_id()
    await st.store.create_elicitation(elicitation_id_hash(eid), user_id)
    base = str(st.settings.public_base_url).rstrip("/")
    url = f"{base}/connect/nanobanana#elicitationId={eid}"
    raise UrlElicitationRequiredError(
        [
            ElicitRequestURLParams(
                message="Register your Gemini API key to generate images.",
                url=url,
                elicitationId=eid,
            )
        ]
    )


def _error_tool_result(request_id: str, err: AppError) -> ErrorToolResult:
    body = {
        "request_id": request_id,
        "status": "error",
        "error": {
            "code": err.code,
            "http_status": err.http_status,
            "message": err.message,
        },
    }
    return ErrorToolResult(
        content=[TextContent(type="text", text=err.message)],
        structured_content=body,
    )


def create_mcp_server() -> FastMCP:
    global _state
    settings = get_settings()
    store = NanobananaStore(settings)
    gemini = GeminiClient(settings)
    key_enc = build_key_encryption(settings)
    gcs: GcsImageStore | None = None
    if settings.gcs_bucket:
        gcs = GcsImageStore(settings)
    _state = AppState(
        settings=settings,
        store=store,
        gemini=gemini,
        key_enc=key_enc,
        gcs=gcs,
        status_rate=UserRateLimiter(20),
        gen_rate_user=UserRateLimiter(6),
    )

    auth = build_auth(settings)

    @asynccontextmanager
    async def lifespan(server: FastMCP):
        yield {}
        await gemini.aclose()

    mcp = FastMCP(
        "nanobanana-proxy",
        auth=auth,
        lifespan=lifespan,
    )

    @mcp.tool(
        name="generate_image",
        description="Generate one image from a text prompt via Gemini; returns a signed URL.",
        auth=require_scopes("images.generate"),
    )
    async def generate_image(
        prompt: str,
        model: str = "gemini-2.5-flash-image",
        aspect_ratio: str | None = None,
        image_size: str | None = None,
        user_id: str = TokenClaim("sub"),
    ) -> ToolResult | ErrorToolResult:
        request_id = new_request_id()
        t0 = time.monotonic()
        st = get_state()
        allowed = active_model_allowlist(st.settings)

        try:
            inp = GenerateImageInput(
                prompt=prompt,
                model=model,
                aspect_ratio=aspect_ratio,
                image_size=image_size,
            )
            inp.validate_capabilities(st.settings, allowed)
            scan_prompt(inp.prompt)
        except AppError as e:
            metrics.GENERATIONS.labels(result="validation_error").inc()
            return _error_tool_result(request_id, e)

        if not st.gen_rate_user.allow(user_id):
            metrics.GENERATIONS.labels(result="rate_limited").inc()
            return _error_tool_result(
                request_id,
                AppError(
                    code=ErrorCode.RATE_LIMITED,
                    message="Rate limit exceeded.",
                ),
            )
        try:
            ok_global = await st.store.try_acquire_global_generation(60)
        except Exception:
            metrics.GENERATIONS.labels(result="global_limit_error").inc()
            return _error_tool_result(
                request_id,
                AppError(
                    code=ErrorCode.SERVICE_UNAVAILABLE,
                    message="Rate limit service unavailable.",
                ),
            )
        if not ok_global:
            metrics.GENERATIONS.labels(result="rate_limited").inc()
            return _error_tool_result(
                request_id,
                AppError(
                    code=ErrorCode.RATE_LIMITED,
                    message="Rate limit exceeded.",
                ),
            )

        cred = await st.store.get_encrypted_credential(user_id)
        status = await st.store.get_credential_status(user_id)

        if status in ("not_configured", "invalid", "expired") or not cred:
            await _raise_credential_elicitation(st, user_id)

        kv = int(cred.get("key_version", 1))
        try:
            api_key = await st.key_enc.decrypt(user_id, kv, cred["encrypted_blob"])
        except Exception:
            metrics.GENERATIONS.labels(result="decrypt_error").inc()
            await _raise_credential_elicitation(st, user_id)

        if inp.model == "gemini-2.5-flash-image":
            eff_size = None
        else:
            eff_size = inp.image_size or "1K"

        try:
            img_bytes, mime, umeta = await st.gemini.generate_image(
                api_key=api_key,
                model=inp.model,
                prompt=inp.prompt,
                aspect_ratio=inp.aspect_ratio,
                image_size=eff_size,
            )
        except AppError as e:
            if e.code == ErrorCode.CREDENTIAL_SETUP_REQUIRED:
                await st.store.mark_credential_invalid(user_id)
                metrics.GENERATIONS.labels(result="upstream_or_app").inc()
                await _raise_credential_elicitation(st, user_id)
            metrics.GENERATIONS.labels(result="upstream_or_app").inc()
            return _error_tool_result(request_id, e)

        if st.gcs is None:
            err = AppError(
                code=ErrorCode.INTERNAL_ERROR,
                message="GCS is not configured.",
            )
            metrics.GENERATIONS.labels(result="no_gcs").inc()
            return _error_tool_result(request_id, err)

        try:
            obj, signed_url, exp = await st.gcs.upload_png_and_sign(
                user_id=user_id,
                request_id=request_id,
                data=img_bytes,
                content_type=mime,
            )
        except Exception:
            metrics.GENERATIONS.labels(result="gcs_error").inc()
            return _error_tool_result(
                request_id,
                AppError(code=ErrorCode.INTERNAL_ERROR, message="Failed to store image."),
            )

        latency_ms = int((time.monotonic() - t0) * 1000)
        metrics.GENERATIONS.labels(result="ok").inc()
        metrics.LATENCY.observe(time.monotonic() - t0)

        _slog.info(
            "generate_image_ok",
            request_id=request_id,
            user_id_hash=user_id_hash(user_id),
            model=inp.model,
            latency_ms=latency_ms,
            image_bytes=len(img_bytes),
            gcs_object=obj,
            prompt_sha256=prompt_fingerprint(inp.prompt)
            if st.settings.log_prompt_hash_only
            else None,
        )

        structured = {
            "request_id": request_id,
            "status": "ok",
            "model": inp.model,
            "mime_type": mime,
            "image_url": signed_url,
            "expires_at": exp.isoformat(),
            "upstream_request_id": umeta.get("upstream_request_id"),
        }

        link = mcp_types.ResourceLink(
            type="resource_link",
            uri=signed_url,
            name="Generated image",
            mimeType=mime,
            title="Generated image",
        )

        return ToolResult(
            content=[link],
            structured_content=structured,
        )

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/api/healthz", methods=["GET"])
    async def healthz_api_alias(_: Request) -> Response:
        """Alternate path if /healthz is blocked by an edge policy (diagnostics)."""
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/readyz", methods=["GET"])
    async def readyz(_: Request) -> Response:
        st = get_state()
        ok, errs = await run_deep_readiness(
            settings=st.settings,
            store=st.store,
            key_enc=st.key_enc,
            gcs=st.gcs,
        )
        if ok:
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "not_ready", "errors": errs}, status_code=503)

    @mcp.custom_route("/metrics", methods=["GET"])
    async def prom_metrics(_: Request) -> Response:
        body, ctype = metrics.metrics_response()
        return Response(content=body, media_type=ctype)

    @mcp.custom_route("/connect/nanobanana", methods=["GET"])
    async def connect_get(request: Request) -> Response:
        return await connect_page(request, get_state().settings)

    @mcp.custom_route("/connect/nanobanana/login", methods=["GET"])
    async def connect_login(request: Request) -> Response:
        return await connect_oauth_login(request, get_state().settings)

    @mcp.custom_route("/connect/nanobanana/oauth/callback", methods=["GET"])
    async def connect_oauth_cb(request: Request) -> Response:
        return await connect_oauth_callback(request, get_state().settings)

    @mcp.custom_route("/connect/nanobanana/logout", methods=["GET"])
    async def connect_logout(request: Request) -> Response:
        return connect_oauth_logout(request)

    @mcp.custom_route("/connect/nanobanana", methods=["POST"])
    async def connect_post(request: Request) -> Response:
        return await connect_submit(
            request,
            settings=get_state().settings,
            store=get_state().store,
            key_enc=get_state().key_enc,
        )

    @mcp.custom_route("/connect/nanobanana/callback", methods=["GET"])
    async def connect_cb(request: Request) -> Response:
        return connect_callback(request)

    @mcp.custom_route("/connect/nanobanana/status", methods=["GET"])
    async def connect_st(request: Request) -> Response:
        return await connect_status(
            request,
            settings=get_state().settings,
            store=get_state().store,
            rate=get_state().status_rate,
        )

    if settings.enable_debug_http_api:

        @mcp.custom_route("/v1/images/generate", methods=["POST"])
        async def debug_generate(request: Request) -> Response:
            st = get_state()
            ip = client_ip(request, st.settings)
            if not is_internal_ip(ip):
                return JSONResponse({"error": "forbidden"}, status_code=403)
            from fastmcp.server.dependencies import get_access_token

            from nanobanana_proxy.scope_http import require_scope
            from starlette.exceptions import HTTPException

            token = get_access_token()
            try:
                require_scope(token, "debug.images.generate")
            except HTTPException as e:
                return JSONResponse({"error": e.detail}, status_code=e.status_code)
            try:
                body = await request.json()
            except Exception:
                return JSONResponse({"error": "invalid json"}, status_code=400)
            try:
                inp = GenerateImageInput.model_validate(body)
                inp.validate_capabilities(st.settings, active_model_allowlist(st.settings))
                scan_prompt(inp.prompt)
            except AppError as e:
                return JSONResponse(
                    {"error": e.code, "message": e.message},
                    status_code=e.http_status or 400,
                )
            # Inline base64 path for debug only — requires manual API key injection via header
            return JSONResponse(
                {"error": "not_implemented", "hint": "Use MCP tool in production"},
                status_code=501,
            )

    return mcp


def http_middleware_stack(settings: Settings) -> list[Middleware]:
    return [
        Middleware(SecurityHeadersMiddleware),
        Middleware(HttpsOnlyMiddleware, settings=settings),
    ]
