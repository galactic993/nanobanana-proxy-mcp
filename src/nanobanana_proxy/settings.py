"""Application configuration (environment / Secret Manager friendly)."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class OAuthIssuerEntry(BaseModel):
    """Single OAuth issuer + JWKS pair."""

    issuer: str
    jwks_uri: str


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    public_base_url: AnyHttpUrl = Field(
        default="http://localhost:8080",
        description="Public HTTPS URL of this service (no trailing slash).",
    )

    @property
    def mcp_resource_audience(self) -> str:
        return f"{str(self.public_base_url).rstrip('/')}/mcp"

    @property
    def connect_base(self) -> str:
        return f"{str(self.public_base_url).rstrip('/')}/connect/nanobanana"

    oauth_issuer_config_json: str = Field(
        default="",
        alias="OAUTH_ISSUER_CONFIG_JSON",
    )

    oauth_issuer_pairs: str = Field(default="", alias="OAUTH_ISSUER_PAIRS")

    oauth_authorization_servers_json: str = Field(
        default="",
        alias="OAUTH_AUTHORIZATION_SERVERS_JSON",
    )

    gemini_api_base: str = Field(
        default="https://generativelanguage.googleapis.com",
    )

    gcs_bucket: str = Field(default="")
    gcs_object_prefix: str = Field(default="")
    gcs_signed_url_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    gcs_signer_service_account_email: str = Field(default="")

    kms_key_name: str = Field(default="", alias="GCP_KMS_KEY_NAME")
    dev_encryption_master_key: SecretStr | None = Field(
        default=None,
        alias="DEV_ENCRYPTION_MASTER_KEY",
    )

    tenant_hash_salt: SecretStr = Field(
        default=SecretStr("dev-tenant-salt-change-me"),
        alias="TENANT_HASH_SALT",
    )

    gcp_project: str = Field(default="", alias="GCP_PROJECT")
    firestore_emulator_host: str | None = Field(default=None, alias="FIRESTORE_EMULATOR_HOST")

    enable_debug_http_api: bool = Field(default=False, alias="ENABLE_DEBUG_HTTP_API")
    enable_high_res_image_size: bool = Field(default=False, alias="ENABLE_HIGH_RES_IMAGE_SIZE")
    disable_preview_models: bool = Field(default=False, alias="DISABLE_PREVIEW_MODELS")

    log_prompt_hash_only: bool = Field(default=True, alias="LOG_PROMPT_HASH_ONLY")
    trust_x_forwarded_for: bool = Field(default=False, alias="TRUST_X_FORWARDED_FOR")

    dev_static_mcp_tokens_json: str = Field(
        default="",
        alias="DEV_STATIC_MCP_TOKENS_JSON",
    )

    connect_browser_oauth_client_id: str = Field(default="", alias="CONNECT_BROWSER_OAUTH_CLIENT_ID")
    connect_browser_oauth_client_secret: SecretStr | None = Field(
        default=None,
        alias="CONNECT_BROWSER_OAUTH_CLIENT_SECRET",
    )
    connect_browser_oauth_authorization_endpoint: str = Field(
        default="",
        alias="CONNECT_BROWSER_OAUTH_AUTHORIZATION_ENDPOINT",
    )
    connect_browser_oauth_token_endpoint: str = Field(
        default="",
        alias="CONNECT_BROWSER_OAUTH_TOKEN_ENDPOINT",
    )
    connect_browser_oauth_scope: str = Field(
        default="openid profile",
        alias="CONNECT_BROWSER_OAUTH_SCOPE",
    )

    @property
    def connect_browser_oauth_redirect_uri(self) -> str:
        return f"{str(self.public_base_url).rstrip('/')}/connect/nanobanana/oauth/callback"

    @property
    def connect_browser_oauth_configured(self) -> bool:
        return bool(
            self.connect_browser_oauth_client_id.strip()
            and self.connect_browser_oauth_authorization_endpoint.strip()
            and self.connect_browser_oauth_token_endpoint.strip()
        )

    @field_validator("oauth_authorization_servers_json", mode="before")
    @classmethod
    def _strip_empty(cls, v: Any) -> Any:
        if v == "":
            return ""
        return v

    def issuer_entries(self) -> list[OAuthIssuerEntry]:
        if self.oauth_issuer_config_json.strip():
            raw = json.loads(self.oauth_issuer_config_json)
            return [OAuthIssuerEntry.model_validate(x) for x in raw]
        if self.oauth_issuer_pairs.strip():
            out: list[OAuthIssuerEntry] = []
            for chunk in self.oauth_issuer_pairs.split(","):
                chunk = chunk.strip()
                if not chunk:
                    continue
                issuer, jwks_uri = chunk.split("|", 1)
                out.append(OAuthIssuerEntry(issuer=issuer.strip(), jwks_uri=jwks_uri.strip()))
            return out
        return []

    def authorization_servers(self) -> list[AnyHttpUrl]:
        if not self.oauth_authorization_servers_json.strip():
            return []
        raw = json.loads(self.oauth_authorization_servers_json)
        return [AnyHttpUrl(x) for x in raw]


@lru_cache
def get_settings() -> Settings:
    return Settings()
