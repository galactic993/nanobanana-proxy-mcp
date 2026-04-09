"""Table-driven capability validation tests."""

from __future__ import annotations

import pytest

from nanobanana_proxy.errors import AppError
from nanobanana_proxy.settings import Settings
from nanobanana_proxy.validation import (
    GenerateImageInput,
    active_model_allowlist,
)


def test_default_model_ok():
    s = Settings()
    inp = GenerateImageInput(prompt="hello", model="gemini-2.5-flash-image")
    inp.validate_capabilities(s, active_model_allowlist(s))


def test_flash_disallows_image_size():
    s = Settings()
    with pytest.raises(AppError) as ei:
        GenerateImageInput(
            prompt="x",
            model="gemini-2.5-flash-image",
            image_size="1K",
        )
    assert ei.value.code == "INVALID_ARGUMENT"


def test_preview_requires_flag_for_2k(monkeypatch):
    monkeypatch.setenv("ENABLE_HIGH_RES_IMAGE_SIZE", "false")
    s = Settings()
    inp = GenerateImageInput(
        prompt="x",
        model="gemini-3.1-flash-image-preview",
        image_size="2K",
    )
    with pytest.raises(AppError) as ei:
        inp.validate_capabilities(s, active_model_allowlist(s))
    assert ei.value.code == "FORBIDDEN"


def test_preview_2k_ok_when_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_HIGH_RES_IMAGE_SIZE", "true")
    s = Settings()
    inp = GenerateImageInput(
        prompt="x",
        model="gemini-3.1-flash-image-preview",
        image_size="2K",
    )
    inp.validate_capabilities(s, active_model_allowlist(s))


@pytest.mark.parametrize(
    "model,ar,size",
    [
        ("gemini-2.5-flash-image", "16:9", None),
        ("gemini-3.1-flash-image-preview", "1:1", "512"),
        ("gemini-3-pro-image-preview", "21:9", "1K"),
    ],
)
def test_capability_matrix_positive(monkeypatch, model: str, ar: str, size: str | None):
    monkeypatch.setenv("ENABLE_HIGH_RES_IMAGE_SIZE", "true")
    s = Settings()
    inp = GenerateImageInput(prompt="x", model=model, aspect_ratio=ar, image_size=size)
    inp.validate_capabilities(s, active_model_allowlist(s))
