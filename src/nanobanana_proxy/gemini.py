"""Gemini generateContent client with retry policy (MVP spec)."""

from __future__ import annotations

import asyncio
import base64
import random
import re
import time
from typing import Any

import httpx
from pydantic import SecretStr

from nanobanana_proxy.errors import AppError, ErrorCode
from nanobanana_proxy.settings import Settings

# Credential-like upstream messages (normalize to CREDENTIAL_SETUP_REQUIRED)
_CRED_HINTS = re.compile(
    r"API key not valid|API_KEY_INVALID|API key expired|permission denied|API key",
    re.IGNORECASE,
)


def _jitter_delay(attempt: int, base_ms: float = 250.0, factor: float = 2.0) -> float:
    cap = base_ms * (factor**attempt)
    return random.uniform(0, cap) / 1000.0


class GeminiClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate_image(
        self,
        *,
        api_key: SecretStr,
        model: str,
        prompt: str,
        aspect_ratio: str | None,
        image_size: str | None,
        deadline_seconds: float = 60.0,
    ) -> tuple[bytes, str, dict[str, Any]]:
        """Return PNG bytes, mime type, upstream meta."""
        url = f"{self._settings.gemini_api_base}/v1beta/models/{model}:generateContent"
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
            },
        }
        img_cfg: dict[str, str] = {}
        if aspect_ratio:
            img_cfg["aspectRatio"] = aspect_ratio
        if image_size and model in (
            "gemini-3.1-flash-image-preview",
            "gemini-3-pro-image-preview",
        ):
            img_cfg["imageSize"] = image_size
        if img_cfg:
            body["generationConfig"]["imageConfig"] = img_cfg

        headers = {"x-goog-api-key": api_key.get_secret_value()}

        overall_deadline = time.monotonic() + deadline_seconds
        retries = 0
        max_retries = 2
        upstream_request_id: str | None = None
        last_status: int | None = None

        attempt = 0
        while True:
            if time.monotonic() > overall_deadline:
                raise AppError(
                    code=ErrorCode.UPSTREAM_TIMEOUT,
                    message="Gemini request exceeded overall deadline.",
                )
            try:
                resp = await self._client.post(url, json=body, headers=headers)
            except httpx.TimeoutException:
                if retries >= max_retries:
                    raise AppError(
                        code=ErrorCode.UPSTREAM_TIMEOUT,
                        message="Gemini request timed out.",
                    )
                retries += 1
                await asyncio.sleep(_jitter_delay(attempt))
                attempt += 1
                continue
            except httpx.RequestError:
                raise AppError(
                    code=ErrorCode.SERVICE_UNAVAILABLE,
                    message="Could not reach Gemini API.",
                )

            last_status = resp.status_code
            if resp.headers.get("x-goog-request-id"):
                upstream_request_id = resp.headers.get("x-goog-request-id")

            if resp.status_code in (429, 500, 502, 503, 504):
                if retries >= max_retries:
                    break
                retries += 1
                await asyncio.sleep(_jitter_delay(attempt))
                attempt += 1
                continue

            if resp.status_code == 401:
                raise AppError(
                    code=ErrorCode.CREDENTIAL_SETUP_REQUIRED,
                    message="Gemini API key rejected (401).",
                )

            if resp.status_code == 403:
                text = resp.text
                if _CRED_HINTS.search(text):
                    raise AppError(
                        code=ErrorCode.CREDENTIAL_SETUP_REQUIRED,
                        message="Gemini API key rejected (403).",
                    )
                raise AppError(
                    code=ErrorCode.UPSTREAM_ERROR,
                    message="Gemini returned 403.",
                    details={"body": text[:500]},
                )

            if resp.status_code >= 400:
                raise AppError(
                    code=ErrorCode.UPSTREAM_ERROR,
                    message=f"Gemini error HTTP {resp.status_code}",
                    details={"body": resp.text[:500]},
                )

            data = resp.json()
            parts = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [])
            )
            image_b64: str | None = None
            mime = "image/png"
            for p in parts:
                inline = p.get("inlineData")
                if inline and inline.get("data"):
                    image_b64 = inline["data"]
                    mime = inline.get("mimeType", mime)
                    break
            if not image_b64:
                raise AppError(
                    code=ErrorCode.UPSTREAM_ERROR,
                    message="Gemini response contained no image data.",
                )

            raw = base64.b64decode(image_b64)
            meta = {
                "upstream_request_id": upstream_request_id,
                "http_status": last_status,
            }
            return raw, mime, meta

        # exhausted retries on 5xx/429
        raise AppError(
            code=ErrorCode.UPSTREAM_ERROR,
            message=f"Gemini unavailable after retries (last HTTP {last_status}).",
        )
