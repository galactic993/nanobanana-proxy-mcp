"""Nano Banana Proxy MCP — Gemini text-to-image via FastMCP."""

from __future__ import annotations

import asyncio
import logging
import os

logger = logging.getLogger(__name__)


def main() -> None:
    from nanobanana_proxy.logging_config import configure_logging
    from nanobanana_proxy.mcp_app import create_mcp_server, http_middleware_stack
    from nanobanana_proxy.settings import get_settings

    configure_logging(json_logs=False)
    settings = get_settings()
    logger.warning(
        "ENABLE_DEBUG_HTTP_API=%s",
        settings.enable_debug_http_api,
    )
    mcp = create_mcp_server()
    port = int(os.environ.get("PORT", "8080"))
    asyncio.run(
        mcp.run_http_async(
            transport="streamable-http",
            port=port,
            host="0.0.0.0",
            middleware=http_middleware_stack(settings),
        )
    )


__all__ = ["main"]
