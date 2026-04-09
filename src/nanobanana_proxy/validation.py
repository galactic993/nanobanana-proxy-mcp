"""Pydantic models and capability validation for generate_image."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from nanobanana_proxy.errors import AppError, ErrorCode
from nanobanana_proxy.settings import Settings

ALLOWED_MODELS_DEFAULT: tuple[str, ...] = (
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-image-preview",
    "gemini-3-pro-image-preview",
)

ASPECT_RATIOS: frozenset[str] = frozenset(
    {
        "1:1",
        "1:4",
        "4:1",
        "1:8",
        "8:1",
        "2:3",
        "3:2",
        "3:4",
        "4:3",
        "4:5",
        "5:4",
        "9:16",
        "16:9",
        "21:9",
    }
)

IMAGE_SIZES: frozenset[str] = frozenset({"512", "1K", "2K", "4K"})


def _supports_image_size(model: str) -> bool:
    return model in (
        "gemini-3.1-flash-image-preview",
        "gemini-3-pro-image-preview",
    )


class GenerateImageInput(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8192)
    model: str = Field(default="gemini-2.5-flash-image")
    aspect_ratio: str | None = None
    image_size: str | None = None

    @field_validator("aspect_ratio")
    @classmethod
    def _aspect(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if v not in ASPECT_RATIOS:
            raise AppError(
                code=ErrorCode.INVALID_ARGUMENT,
                message=f"Invalid aspect_ratio: {v!r}",
            )
        return v

    @field_validator("image_size")
    @classmethod
    def _size(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if v not in IMAGE_SIZES:
            raise AppError(
                code=ErrorCode.INVALID_ARGUMENT,
                message=f"Invalid image_size: {v!r}",
            )
        return v

    @model_validator(mode="after")
    def _image_size_model_matrix(self) -> GenerateImageInput:
        if not _supports_image_size(self.model) and self.image_size is not None:
            raise AppError(
                code=ErrorCode.INVALID_ARGUMENT,
                message=f"image_size is not supported for model {self.model!r}",
            )
        return self

    def validate_capabilities(
        self,
        settings: Settings,
        allowed_models: frozenset[str],
    ) -> None:
        if self.model not in allowed_models:
            raise AppError(
                code=ErrorCode.FORBIDDEN,
                message=f"Model not allowed: {self.model!r}",
            )
        if settings.disable_preview_models and self.model.endswith("-preview"):
            raise AppError(
                code=ErrorCode.FORBIDDEN,
                message="Preview models are disabled.",
            )
        if _supports_image_size(self.model):
            effective_size = self.image_size or "1K"
            if effective_size in ("2K", "4K") and not settings.enable_high_res_image_size:
                raise AppError(
                    code=ErrorCode.FORBIDDEN,
                    message="High resolution image_size requires ENABLE_HIGH_RES_IMAGE_SIZE.",
                )


def active_model_allowlist(settings: Settings) -> frozenset[str]:
    base = set(ALLOWED_MODELS_DEFAULT)
    if settings.disable_preview_models:
        base = {m for m in base if not m.endswith("-preview")}
    return frozenset(base)
