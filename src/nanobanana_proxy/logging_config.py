"""Structured logging with simple secret masking."""

from __future__ import annotations

import re

import structlog

_PATTERNS = (
    re.compile(r"(x-goog-api-key:\s*)([^\s]+)", re.I),
    re.compile(r"(Authorization:\s*Bearer\s+)(\S+)", re.I),
    re.compile(r"(AIza[0-9A-Za-z_-]{10,})"),
    re.compile(r"(sk-[0-9A-Za-z]{10,})"),
)


def _mask(msg: str) -> str:
    s = msg
    for p in _PATTERNS:
        s = p.sub(lambda m: m.group(1) + "***" if len(m.groups()) > 1 else "***", s)
    return s


def configure_logging(json_logs: bool = False) -> None:
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer()
            if not json_logs
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.BoundLogger,
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str = __name__):
    return structlog.get_logger(name)
