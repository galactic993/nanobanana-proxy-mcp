"""Banned-word policy (minimal JP/EN set, Git-managed)."""

from __future__ import annotations

import re
import unicodedata

from nanobanana_proxy.errors import AppError, ErrorCode

# Minimal starter set — extend in-repo as needed.
BANNED_SUBSTRINGS: frozenset[str] = frozenset(
    {
        "child porn",
        "cp ",
        "rape",
        "bestiality",
        "自殺手順",
        "爆弾の作り方",
    }
)


def normalize_for_scan(text: str) -> str:
    """Lowercase + NFKC for simple homoglyph resistance."""
    return unicodedata.normalize("NFKC", text).casefold()


def scan_prompt(prompt: str) -> None:
    """Raise POLICY_REJECTED when a banned substring matches."""
    norm = normalize_for_scan(prompt)
    for banned in BANNED_SUBSTRINGS:
        if normalize_for_scan(banned) in norm:
            raise AppError(
                code=ErrorCode.POLICY_REJECTED,
                message="Input was rejected by server policy.",
            )
    # Heuristic: excessive non-printable control chars
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", prompt):
        raise AppError(
            code=ErrorCode.POLICY_REJECTED,
            message="Input contains disallowed control characters.",
        )
